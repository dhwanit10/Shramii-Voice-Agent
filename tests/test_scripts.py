"""Tests for the Phase 6 scripts. They use prepared results: no database, Gemini or LangSmith."""

import asyncio
import sys
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from langsmith import Client

from app.config import ConfigError, Settings
from app.graph.build import mermaid_text
from scripts import export_diagram, record_traces, run_test_cases
from scripts.run_test_cases import CASES, FAIL, NOT_RUN, PASS, Case, CaseResult, SavedCall

WRONG_KEY = CASES[0]
UNCLEAR_TIME = CASES[3]
SORRY = "Sorry, that is not a valid option. Please press 1, 2, or 3."


def settings(**changes: Any) -> Settings:
    """Settings that never use the values of the real .env file."""
    values = {
        "app_env": "test",
        "postgres_test_db": "shramii_test",
        "mongodb_test_db": "shramii_test",
        "google_api_key": "fake",
        "batch_pause_seconds": 0,
        "langsmith_tracing": True,
        "langsmith_api_key": "fake",
        "langsmith_project": "demo",
        "langsmith_agent_id": None,
        "langsmith_agent_environment": None,
        "langsmith_workspace_id": None,
    }
    return Settings.model_validate(values | changes)


def saved_wrong_key_call() -> SavedCall:
    """What the databases contain after a correct run of case 1."""
    return SavedCall(
        call_id="call-1",
        visit={
            "status": "pending_confirmation",
            "last_call_outcome": "invalid_input",
            "slot": "09:00-11:00",
            "needs_human": False,
            "do_not_call": False,
        },
        responses=["dtmf: 7 (not valid)", "hangup"],
        places={"C101": "09:00-11:00 (T1)"},
        moved={},
        double_booked=[],
        transcript=[
            {"speaker": "agent", "text": "Press 1, 2 or 3."},
            {"speaker": "customer", "text": "7"},
            {"speaker": "agent", "text": SORRY},
            {"speaker": "customer", "text": "The customer hung up."},
        ],
        details=None,
        log={
            "decision": "invalid_input",
            "reason": "The customer pressed only wrong keys.",
            "execution_logs": [{"node": "calling_agent", "output": {}, "error": None}],
        },
        handoff=None,
    )


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> dict[str, SavedCall]:
    """Replace the databases and the call. The test can change what was "saved"."""
    result = {"call": saved_wrong_key_call()}
    monkeypatch.setattr(run_test_cases.seed, "reset_demo_data", lambda: None)
    monkeypatch.setattr(run_test_cases.queries, "schedule_rows", lambda: [])
    monkeypatch.setattr(
        run_test_cases.runner,
        "run_scripted_call",
        lambda *_, **__: SimpleNamespace(call_id="call-1"),
    )
    monkeypatch.setattr(run_test_cases, "read_saved_call", lambda *_: result["call"])
    return result


# --- run_test_cases --------------------------------------------------------------------------


def test_case_passes_only_with_the_expected_saved_values(saved: dict[str, SavedCall]) -> None:
    result = run_test_cases.run_case(WRONG_KEY)
    assert [check.name for check in result.checks if not check.passed] == []
    assert result.status == PASS


def test_report_marks_a_failing_check_as_failed(saved: dict[str, SavedCall]) -> None:
    changed = {**saved["call"].visit, "status": "confirmed"}
    saved["call"] = replace(saved["call"], visit=changed)
    result = run_test_cases.run_case(WRONG_KEY)
    report = run_test_cases.build_report([result], settings())
    assert result.status == FAIL
    assert "0 passed, 1 failed, 0 not run" in report
    assert "| Visit status | pending_confirmation | confirmed | **FAIL** |" in report
    assert "Failed checks: Visit status." in report


def test_missing_mongodb_documents_are_a_failure(saved: dict[str, SavedCall]) -> None:
    saved["call"] = replace(saved["call"], log=None, transcript=None)
    result = run_test_cases.run_case(WRONG_KEY)
    assert result.status == FAIL
    assert "no decision log in MongoDB" in run_test_cases.build_report([result], settings())


@pytest.mark.parametrize("case", CASES, ids=lambda case: f"case_{case.number}")
def test_no_case_can_pass_after_a_technical_error(case: Case) -> None:
    """A technical error also sends the call to a person, which looks like a correct result."""
    call = saved_wrong_key_call()
    assert call.log is not None
    step = {"node": "detail_agent", "output": {}, "state_change": {}, "error": "Gemini failed."}
    broken = replace(call, log={**call.log, "execution_logs": [step]})
    checks = case.checks([broken] * len(case.calls))
    assert not checks[0].passed
    assert checks[0].actual == "detail_agent: Gemini failed."


def test_an_error_fails_the_case_without_showing_its_text(
    saved: dict[str, SavedCall], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_call(*_: object, **__: object) -> None:
        raise RuntimeError("password=secret")

    monkeypatch.setattr(run_test_cases.runner, "run_scripted_call", broken_call)
    result = run_test_cases.run_case(WRONG_KEY)
    report = run_test_cases.build_report([result], settings())
    assert result.status == FAIL
    assert "Unexpected problem (RuntimeError)." in report
    assert "secret" not in report


def test_missing_gemini_key_means_not_run(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[int] = []

    def fake_run(case: Case) -> CaseResult:
        ran.append(case.number)
        return CaseResult(case, PASS)

    monkeypatch.setattr(run_test_cases, "run_case", fake_run)
    results = run_test_cases.run_cases(CASES, settings(google_api_key=None))
    not_run = [result.case.number for result in results if result.status == NOT_RUN]
    assert not_run == [3, 4, 5, 7]
    assert ran == [1, 2, 6, 8]
    assert "4 passed, 0 failed, 4 not run" in run_test_cases.build_report(results, settings())


@pytest.mark.parametrize("status, exit_code", [(PASS, 0), (FAIL, 1), (NOT_RUN, 1)])
def test_exit_code_and_report_file(
    status: str, exit_code: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    report = tmp_path / "test_report.md"
    monkeypatch.setattr(run_test_cases, "REPORT", report)
    monkeypatch.setattr(run_test_cases, "get_settings", settings)
    monkeypatch.setattr(run_test_cases, "initialise", lambda _: None)
    monkeypatch.setattr(
        run_test_cases, "run_cases", lambda cases, _: [CaseResult(case, status) for case in cases]
    )
    monkeypatch.setattr(sys, "argv", ["run_test_cases", "--case", "4"])
    assert run_test_cases.main() == exit_code
    assert not report.exists()  # One case does not replace the full report.

    monkeypatch.setattr(sys, "argv", ["run_test_cases"])
    assert run_test_cases.main() == exit_code
    assert "## Case 8" in report.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "changes",
    [
        {"postgres_test_db": "shramii"},
        {"mongodb_test_db": "shramii"},
        {"app_env": "main"},
        {"postgres_test_db": "other_test"},
    ],
)
def test_other_databases_are_refused(changes: dict[str, str]) -> None:
    with pytest.raises(ConfigError):
        run_test_cases.require_test_databases(settings(**changes))


def test_double_bookings_are_found() -> None:
    schedule = [
        {"technician_id": "T1", "slot": "09:00-11:00", "customer_id": "C101"},
        {"technician_id": "T1", "slot": "09:00-11:00", "customer_id": "C107"},
        {"technician_id": "T2", "slot": "11:00-13:00", "customer_id": "C107"},
    ]
    assert run_test_cases.find_double_bookings(schedule) == ["T1 at 09:00-11:00", "C107"]
    assert run_test_cases.find_double_bookings(schedule[:1]) == []


# --- record_traces ---------------------------------------------------------------------------


class FakeLangSmith:
    """Answers like the LangSmith client. The first search finds nothing, as in real life."""

    def __init__(self, names: list[str]) -> None:
        self.names, self.searches = names, 0
        self.shared: list[str] = []
        self.looked_up: list[str] = []
        self.sessions = SimpleNamespace(resolve=self.resolve)
        self.runs = SimpleNamespace(
            query=self.query,
            get_url=self.get_url,
            retrieve=self.retrieve,
            share=SimpleNamespace(create=self.create_share),
        )

    def flush(self, timeout: float) -> None:
        pass

    async def aread_project(self, *, project_name: str) -> SimpleNamespace:
        self.looked_up.append(project_name)
        return SimpleNamespace(id="project-1")

    async def resolve(self, *, kind: str, id: str, environment: str) -> SimpleNamespace:
        self.looked_up.append(f"{kind} {id} {environment}")
        return SimpleNamespace(session_id="agent-project")

    async def query(self, **_: object) -> AsyncIterator[SimpleNamespace]:
        self.searches += 1
        if self.searches > 1:
            for name in self.names:
                yield SimpleNamespace(id=f"id of {name}", name=name)

    async def get_url(self, run_id: str, *, project_id: str, trace_id: str) -> SimpleNamespace:
        return SimpleNamespace(url=f"https://private/{run_id}")

    async def create_share(self, run_id: str, *, session_id: str, trace_id: str) -> None:
        self.shared.append(run_id)

    async def retrieve(self, run_id: str, **_: object) -> SimpleNamespace:
        return SimpleNamespace(share_url=f"https://public/{run_id}")


def new_traces() -> list[record_traces.Trace]:
    return [
        record_traces.Trace(
            title=example.title, customer_id=example.customer_id, about="", name=name, call_id="c"
        )
        for example, name in zip(record_traces.EXAMPLES, ["one", "two"], strict=True)
    ]


@pytest.fixture
def langsmith(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeLangSmith:
    """Replace LangSmith, the calls and the output files."""
    client = FakeLangSmith(["other", "one", "two"])
    monkeypatch.setattr(record_traces, "WAIT_SECONDS", 0)
    monkeypatch.setattr(record_traces, "LINKS_FILE", tmp_path / "traces.md")
    monkeypatch.setattr(record_traces, "DATA_FILE", tmp_path / "traces.json")
    monkeypatch.setattr(record_traces, "get_settings", settings)
    monkeypatch.setattr(record_traces, "export_langsmith_environment", lambda _: True)
    monkeypatch.setattr(record_traces, "initialise", lambda _: None)
    monkeypatch.setattr(record_traces, "record_examples", new_traces)
    monkeypatch.setattr(record_traces, "get_cached_client", lambda: client)
    monkeypatch.setattr(record_traces, "Client", lambda **_: client)
    return client


def run_record_traces(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> int:
    monkeypatch.setattr(sys, "argv", ["record_traces", *arguments])
    return record_traces.main()


def forbid_new_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_: object) -> None:
        raise AssertionError("--share must not use the databases or make calls.")

    for name in ("initialise", "record_examples", "export_langsmith_environment"):
        monkeypatch.setattr(record_traces, name, forbidden)


def test_recording_makes_nothing_public(
    langsmith: FakeLangSmith, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert run_record_traces(monkeypatch) == 0
    page = record_traces.LINKS_FILE.read_text(encoding="utf-8")
    assert "https://private/id of one" in page
    assert page.count("Public link: not shared") == 2
    assert langsmith.shared == []


def test_the_agent_address_is_used_to_find_the_traces(
    langsmith: FakeLangSmith, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_record_traces(monkeypatch)
    changed = settings(langsmith_agent_id="voice-agent", langsmith_agent_environment="local")
    monkeypatch.setattr(record_traces, "get_settings", lambda: changed)
    assert run_record_traces(monkeypatch) == 0
    assert langsmith.looked_up == ["demo", "AGENT voice-agent LOCAL"]
    recording = record_traces.load_recording()
    assert recording is not None and recording.project_id == "agent-project"


def test_half_an_agent_address_is_explained(
    langsmith: FakeLangSmith, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    changed = settings(langsmith_agent_id="voice-agent")
    monkeypatch.setattr(record_traces, "get_settings", lambda: changed)
    forbid_new_calls(monkeypatch)
    assert run_record_traces(monkeypatch) == 1
    assert "LANGSMITH_AGENT_ENVIRONMENT is not" in capsys.readouterr().err


def test_share_publishes_the_recorded_traces_without_new_calls(
    langsmith: FakeLangSmith, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run_record_traces(monkeypatch)
    forbid_new_calls(monkeypatch)
    # Sharing needs neither Gemini nor tracing, only the LangSmith key.
    changed = settings(google_api_key=None, langsmith_tracing=False)
    monkeypatch.setattr(record_traces, "get_settings", lambda: changed)
    capsys.readouterr()

    assert run_record_traces(monkeypatch, "--share") == 0
    assert langsmith.shared == ["id of one", "id of two"]
    assert capsys.readouterr().out.startswith("WARNING: --share makes both traces public.")
    page = record_traces.LINKS_FILE.read_text(encoding="utf-8")
    assert "https://private/id of one" in page
    assert "https://public/id of two" in page


def test_share_keeps_a_link_that_is_already_public(
    langsmith: FakeLangSmith, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_record_traces(monkeypatch)
    recording = record_traces.load_recording()
    assert recording is not None
    recording.traces[0].public_url = "https://public/first link"
    record_traces.save_recording(recording)

    assert run_record_traces(monkeypatch, "--share") == 0
    assert langsmith.shared == ["id of two"]
    assert "https://public/first link" in record_traces.LINKS_FILE.read_text(encoding="utf-8")


def test_share_before_recording_explains_what_to_do(
    langsmith: FakeLangSmith, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    forbid_new_calls(monkeypatch)
    assert run_record_traces(monkeypatch, "--share") == 1
    assert "First run: python -m scripts.record_traces" in capsys.readouterr().err
    assert langsmith.shared == []


def test_recording_again_warns_about_public_traces(
    langsmith: FakeLangSmith, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run_record_traces(monkeypatch)
    run_record_traces(monkeypatch)
    assert "stay public" not in capsys.readouterr().out

    run_record_traces(monkeypatch, "--share")
    capsys.readouterr()
    assert run_record_traces(monkeypatch) == 0
    output = capsys.readouterr().out
    assert "stay public" in output
    assert "https://public/id of one" in output


def test_a_failed_share_is_remembered_as_possibly_public(
    langsmith: FakeLangSmith, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def no_link(*_: object, **__: object) -> SimpleNamespace:
        return SimpleNamespace(share_url=None)

    run_record_traces(monkeypatch)
    monkeypatch.setattr(langsmith.runs, "retrieve", no_link)
    assert run_record_traces(monkeypatch, "--share") == 1
    assert "may already be public" in capsys.readouterr().err
    assert "Public link: unknown" in record_traces.LINKS_FILE.read_text(encoding="utf-8")
    run_record_traces(monkeypatch)
    assert "- one: https://private/id of one" in capsys.readouterr().out


def test_no_trace_is_recorded_without_tracing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(record_traces, "get_settings", lambda: settings(langsmith_api_key=None))
    assert run_record_traces(monkeypatch) == 1
    assert "LANGSMITH_API_KEY=<your key>" in capsys.readouterr().err


def test_langsmith_errors_are_limited_and_do_not_show_their_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts: list[int] = []

    async def broken() -> str | None:
        attempts.append(1)
        raise RuntimeError("key lsv2_secret was refused")

    monkeypatch.setattr(record_traces, "WAIT_SECONDS", 0)
    with pytest.raises(record_traces.TraceError) as caught:
        asyncio.run(record_traces.wait_for(broken))
    assert "secret" not in str(caught.value)
    assert len(attempts) == record_traces.ATTEMPTS


def test_trace_that_never_appears_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(record_traces, "WAIT_SECONDS", 0)
    client = cast(Client, FakeLangSmith([]))
    with pytest.raises(record_traces.TraceError, match="did not appear"):
        asyncio.run(record_traces.find_traces(client, settings(), new_traces(), datetime.now(UTC)))


# --- export_diagram --------------------------------------------------------------------------


def test_diagram_page_is_current_and_keeps_every_arrow() -> None:
    page = export_diagram.build_page()
    arrows = [line for line in mermaid_text().splitlines() if "->" in line]
    assert arrows
    assert all(arrow in page for arrow in arrows)
    assert "<p>" not in page
    assert "```mermaid\n---\nconfig:" in page  # The settings must be the first lines.
    assert export_diagram.DIAGRAM_FILE.read_text(encoding="utf-8") == page
