"""Record two example calls in LangSmith: one successful and one that needs a person.

python -m scripts.record_traces           record both and write their private links
python -m scripts.record_traces --share   make the recorded traces public, without new calls

Recording uses the real Gemini API and the shramii_test databases, which are reset first. The
links are written to outputs/langsmith_traces.md, and the IDs that --share needs to
outputs/langsmith_traces.json. Nothing is made public without --share.
"""

import argparse
import asyncio
import logging
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from uuid import uuid4
from zoneinfo import ZoneInfo

# Set before the app is imported, so this script can never open the main databases.
os.environ["APP_ENV"] = "test"

from langsmith import Client, agent_address
from langsmith.run_trees import get_cached_client
from langsmith.utils import LangSmithAuthError
from pydantic import BaseModel, ValidationError

from app.config import (
    PROJECT_ROOT,
    TIMEZONE,
    Settings,
    export_langsmith_environment,
    get_settings,
)
from app.db import seed
from app.graph.node_log import safe_message
from app.rag.answer import NOT_WORKING, NOT_WORKING_HINDI
from app.simulation import batch, runner
from app.simulation.runner import CallView
from scripts.init_db import initialise
from scripts.run_test_cases import require_test_databases

LINKS_FILE = PROJECT_ROOT / "outputs" / "langsmith_traces.md"
DATA_FILE = PROJECT_ROOT / "outputs" / "langsmith_traces.json"

FLUSH_SECONDS = 30
# New runs appear in LangSmith with a delay, so each question is repeated for up to 30 seconds.
ATTEMPTS = 10
WAIT_SECONDS = 3.0

SETUP_STEPS = """\
LangSmith tracing is not set up, so no trace was recorded.
1. Create a free account at https://smith.langchain.com.
2. Open Settings, then API Keys, and create a key.
3. Add these lines to .env:
     LANGSMITH_TRACING=true
     LANGSMITH_API_KEY=<your key>
   If your workspace lists agents, also add:
     LANGSMITH_AGENT_ID=<the agent's ID, such as voice-agent>
     LANGSMITH_AGENT_ENVIRONMENT=local
   If it lists projects, add this instead:
     LANGSMITH_PROJECT=shramii-voice-agent
4. If your account is not in the default US region, set LANGSMITH_ENDPOINT to the API address of
   your region, such as https://aws.api.smith.langchain.com.
5. Run this script again: python -m scripts.record_traces"""

SHARE_WARNING = """\
WARNING: --share makes both traces public. Anyone with a link can read the whole trace without
logging in: the customer's words, the prompts, the extracted details and the decision.
To undo this, open the trace in LangSmith, choose Share and turn the public link off."""

STILL_PUBLIC = """\
WARNING: these earlier traces stay public, and their links will be replaced in the links file.
To stop sharing one, open it in LangSmith, choose Share and turn the public link off."""


class TraceError(RuntimeError):
    """A trace could not be recorded or found. The message is safe to show."""


@dataclass(frozen=True)
class Example:
    title: str
    customer_id: str  # The script of this customer comes from data/batch_script.json.
    about: str
    problem: Callable[[CallView], str | None]  # Why the call is not a good example, or None


class Trace(BaseModel):
    title: str
    customer_id: str
    about: str
    name: str
    call_id: str
    run_id: str = ""
    private_url: str = ""
    public_url: str | None = None
    # Saved before LangSmith is asked, so a failure in between cannot hide a public trace.
    share_started: bool = False


class Recording(BaseModel):
    """What --share needs to find the traces again. It contains no key or password."""

    project_id: str
    recorded_at: datetime
    traces: list[Trace]


# --- Recording the calls ---------------------------------------------------------------------


def success_problem(view: CallView) -> str | None:
    decision, details, visit = view.decision or {}, view.details or {}, view.visit or {}
    if decision.get("decision") != "scheduled" or visit.get("status") != "confirmed":
        return "The visit was not confirmed."
    if not details.get("problem") or not details.get("landmark"):
        return "The details were not extracted."
    return None if visit.get("technician") else "No technician is assigned."


def failure_problem(view: CallView) -> str | None:
    answers = [
        step["output"]["rag_answer"]
        for step in view.execution_logs
        if step["node"] == "rag_tool" and step["output"].get("rag_answer")
    ]
    if not answers or not answers[-1]["sources"]:
        return "The knowledge base was not searched."
    if answers[-1]["answered"] or answers[-1]["answer"] in (NOT_WORKING, NOT_WORKING_HINDI):
        return "The question was answered, or Gemini failed."
    handed_off = (view.decision or {}).get("decision") == "human_handoff"
    return None if handed_off else "The call was not handed to a person."


EXAMPLES = [
    Example(
        "Successful call",
        "C101",
        "The customer confirms, the details are extracted and a technician is assigned.",
        success_problem,
    ),
    Example(
        "Failed call",
        "C108",
        "The customer asks for the compressor price. The knowledge base has no answer, so the "
        "call is handed to a person.",
        failure_problem,
    ),
]


def record_examples() -> list[Trace]:
    """Run both calls. Stop if one did not go as described, so no wrong example is written."""
    scripts = {call.customer_id: call.inputs for call in batch.load_script()}
    seed.reset_demo_data()
    traces = []
    for example in EXAMPLES:
        # The runner does not return the run's ID, so a unique name is used to find it later.
        name = f"{example.title} {example.customer_id} {uuid4().hex[:8]}"
        view = runner.run_scripted_call(
            example.customer_id, scripts[example.customer_id], trace_name=name
        )
        problem = view.error or example.problem(view)
        if problem:
            raise TraceError(f"{example.title}: {problem} No links were written.")
        print(f"{example.title}: recorded as '{name}'")
        traces.append(
            Trace(
                title=example.title,
                customer_id=example.customer_id,
                about=example.about,
                name=name,
                call_id=view.call_id,
            )
        )
    return traces


# --- Asking LangSmith for the links ----------------------------------------------------------


def key_refused(error: BaseException | None) -> bool:
    status = getattr(error, "status_code", None)
    return isinstance(error, LangSmithAuthError) or status in (401, 403)


def describe_langsmith_error(error: BaseException | None) -> str:
    """Describe an error in our own words. LangSmith's text could contain an ID or a key."""
    if error is None:
        return "The trace did not appear in LangSmith in time. Try again in a minute."
    if key_refused(error):
        return "LangSmith refused the API key. Check LANGSMITH_API_KEY and LANGSMITH_ENDPOINT."
    if getattr(error, "status_code", None) == 404:
        return (
            "LangSmith could not find the agent, project or trace. Check the LANGSMITH_* settings, "
            "and that it was not deleted."
        )
    if getattr(error, "status_code", None) == 429:
        return "LangSmith's request limit was reached. Try again later."
    return f"LangSmith did not answer as expected ({type(error).__name__})."


async def wait_for(ask: Callable[[], Awaitable[str | None]]) -> str:
    """Repeat a question until LangSmith has the answer, but only a limited number of times."""
    last_error: Exception | None = None
    for attempt in range(ATTEMPTS):
        if attempt:
            await asyncio.sleep(WAIT_SECONDS)
        try:
            answer = await ask()
        except Exception as error:
            last_error = error
            if key_refused(error):
                break  # Waiting does not repair a wrong key.
            continue
        if answer:
            return answer
        last_error = None
    raise TraceError(describe_langsmith_error(last_error))


async def find_project(client: Client, settings: Settings) -> str:
    """Return the ID of the project with the traces. Each agent environment has its own one."""
    if settings.langsmith_agent:
        agent = await client.sessions.resolve(**agent_address(*settings.langsmith_agent))
        return agent.session_id
    project = await client.aread_project(project_name=settings.langsmith_project)
    return str(project.id)


async def find_run(client: Client, project_id: str, name: str, since: datetime) -> str | None:
    """Find the parent run of a call by its unique name."""
    runs = client.runs.query(
        project_ids=[project_id], is_root=True, min_start_time=since, selects=["ID", "NAME"]
    )
    async for run in runs:
        if run.name == name:
            return run.id
    return None


async def read_private_url(client: Client, project_id: str, run_id: str) -> str | None:
    # A parent run has the same ID as its trace.
    response = await client.runs.get_url(run_id, project_id=project_id, trace_id=run_id)
    return response.url


async def create_public_link(client: Client, project_id: str, run_id: str) -> str | None:
    """Make a trace public. Doing it again returns the same link."""
    await client.runs.share.create(run_id, session_id=project_id, trace_id=run_id)
    run = await client.runs.retrieve(run_id, project_id=project_id, selects=["SHARE_URL"])
    return run.share_url


async def find_traces(
    client: Client, settings: Settings, traces: list[Trace], since: datetime
) -> Recording:
    """Find the new traces and add their IDs and private links."""
    project_id = await wait_for(partial(find_project, client, settings))
    for trace in traces:
        trace.run_id = await wait_for(partial(find_run, client, project_id, trace.name, since))
        trace.private_url = await wait_for(
            partial(read_private_url, client, project_id, trace.run_id)
        )
    return Recording(project_id=project_id, recorded_at=datetime.now(UTC), traces=traces)


async def share_traces(client: Client, recording: Recording) -> None:
    """Make the recorded traces public. A trace that already has a public link keeps it."""
    for trace in recording.traces:
        if trace.public_url:
            continue
        trace.share_started = True
        save_recording(recording)
        try:
            trace.public_url = await wait_for(
                partial(create_public_link, client, recording.project_id, trace.run_id)
            )
        except TraceError as error:
            raise TraceError(
                f"{error} The trace '{trace.name}' may already be public. Open it to check."
            ) from None
        save_recording(recording)  # After each one, so the files always show what is public.


# --- The two output files ---------------------------------------------------------------------


def public_text(trace: Trace) -> str:
    if trace.public_url:
        return trace.public_url
    return "unknown, open the private link to check" if trace.share_started else "not shared"


def build_page(recording: Recording) -> str:
    recorded_at = recording.recorded_at.astimezone(ZoneInfo(TIMEZONE))
    lines = [
        "# LangSmith traces",
        "",
        "Written by `python -m scripts.record_traces` from real calls with demo data on "
        f"{recorded_at:%Y-%m-%d %H:%M} ({TIMEZONE}).",
        "",
        "A private link opens only for members of the LangSmith workspace. A public link opens "
        "for anyone.",
    ]
    for trace in recording.traces:
        lines += [
            "",
            f"## {trace.title} ({trace.customer_id})",
            "",
            trace.about,
            "",
            f"- Trace name: `{trace.name}`",
            f"- Call: `{trace.call_id}`",
            f"- Private link: {trace.private_url}",
            f"- Public link: {public_text(trace)}",
        ]
    return "\n".join(lines) + "\n"


def save_recording(recording: Recording) -> None:
    DATA_FILE.parent.mkdir(exist_ok=True)
    DATA_FILE.write_text(recording.model_dump_json(indent=2) + "\n", encoding="utf-8")
    LINKS_FILE.write_text(build_page(recording), encoding="utf-8")


def load_recording() -> Recording | None:
    """Return the last recording, or None if nothing has been recorded yet."""
    if not DATA_FILE.exists():
        return None
    try:
        return Recording.model_validate_json(DATA_FILE.read_text(encoding="utf-8"))
    except (ValidationError, UnicodeDecodeError):
        raise TraceError(f"{DATA_FILE.name} is damaged, so the traces are not known.") from None


# --- The two commands ------------------------------------------------------------------------


def setup_problem(settings: Settings) -> str | None:
    """Return what must be set up before recording, or None if everything is ready."""
    if settings.langsmith_agent_problem:
        return settings.langsmith_agent_problem
    if not settings.tracing_enabled:
        return SETUP_STEPS
    if not settings.google_configured:
        return "GOOGLE_API_KEY is not set. Both calls need Gemini. Add the key to .env."
    return None


def warn_about_public_traces() -> None:
    """Recording again replaces the links file, but it does not make old traces private."""
    try:
        earlier = load_recording()
    except TraceError as error:
        print(f"WARNING: {error} Check in LangSmith whether earlier traces are still public.")
        return
    public = [trace for trace in earlier.traces if trace.share_started] if earlier else []
    if public:
        print(STILL_PUBLIC)
        for trace in public:
            print(f"- {trace.name}: {trace.public_url or trace.private_url}")


def record() -> Recording:
    """Make both calls and save their private links."""
    settings = get_settings()
    if problem := setup_problem(settings):
        raise TraceError(problem)
    require_test_databases(settings)
    warn_about_public_traces()
    export_langsmith_environment(settings)
    initialise("test")
    since = datetime.now(UTC) - timedelta(minutes=10)  # Allows for a clock that is wrong.
    traces = record_examples()
    client = get_cached_client()  # The client that LangChain and the runner also use.
    client.flush(timeout=FLUSH_SECONDS)
    recording = asyncio.run(find_traces(client, settings, traces, since))
    save_recording(recording)
    return recording


def share() -> Recording:
    """Make the saved traces public. This makes no call and uses no database or Gemini."""
    recording = load_recording()
    if recording is None:
        raise TraceError(
            "Nothing has been recorded yet. First run: python -m scripts.record_traces"
        )
    settings = get_settings()
    if settings.langsmith_api_key is None:
        raise TraceError("LANGSMITH_API_KEY is not set. Add it to .env.")
    print(SHARE_WARNING)
    client = Client(
        api_url=settings.langsmith_endpoint,
        api_key=settings.langsmith_api_key.get_secret_value(),
        workspace_id=settings.langsmith_workspace_id,
    )
    asyncio.run(share_traces(client, recording))
    return recording


def main() -> int:
    parser = argparse.ArgumentParser(description="Record or share two example traces.")
    parser.add_argument(
        "--share", action="store_true", help="make the recorded traces public, without new calls"
    )
    arguments = parser.parse_args()
    # LangSmith's own log messages can contain addresses and IDs.
    logging.getLogger("langsmith").setLevel(logging.CRITICAL)

    try:
        recording = share() if arguments.share else record()
    except TraceError as error:
        print(error, file=sys.stderr)
        return 1
    except Exception as error:
        print(f"Stopped: {safe_message(error)}", file=sys.stderr)
        return 1

    for trace in recording.traces:
        print(f"{trace.title}: {trace.private_url} (private)")
        if trace.public_url:
            print(f"{trace.title}: {trace.public_url} (PUBLIC)")
    print(f"Links: {LINKS_FILE}")
    if not arguments.share:
        print("These new traces are private. Look at them, then use --share to make them public.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
