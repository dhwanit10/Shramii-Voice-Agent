"""The runner and the batch, with calls saved in PostgreSQL."""

import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Any
from uuid import UUID

import langsmith
import psycopg
import pytest
from langchain_core.language_models import FakeListChatModel
from langsmith import agent_address
from pydantic import SecretStr

from app import config
from app.config import get_settings
from app.db import outbox, seed
from app.db.common import DatabaseUnavailableError
from app.graph.nodes import detail_agent
from app.rag import answer
from app.schemas import CustomerInput, CustomerTurn, InputType, Intent, RagResult
from app.services import extraction, handoffs, queries
from app.simulation import batch, runner
from app.simulation.batch import BatchRow, BatchRunningError
from tests.graph.conftest import FULL, StubAI, count, not_answered, turn


def key(value: str) -> CustomerInput:
    return CustomerInput(type=InputType.DTMF, value=value)


def speech(value: str = "(prepared answer)") -> CustomerInput:
    return CustomerInput(type=InputType.SPEECH, value=value)


# --- Runner ----------------------------------------------------------------------------------


def test_a_call_from_start_to_finish(ai: StubAI) -> None:
    view = runner.start_call("C101")
    assert (view.finished, view.awaiting, view.current_node) == (False, "menu", "wait_for_customer")
    assert view.execution_logs[-1]["status"] == "waiting"
    assert view.decision is None

    view = runner.send_input(view.call_id, key("1"))
    assert view.awaiting == "details"
    assert [line["speaker"] for line in view.transcript] == ["agent", "customer", "agent"]
    assert view.transcript[1]["text"] == "1"
    assert view.transcript[1]["input_type"] == "dtmf"

    ai.turns = [turn(**FULL)]
    view = runner.send_input(view.call_id, speech())
    assert view.finished
    assert (view.awaiting, view.current_node, view.offered_slots) == (None, None, [])
    assert view.decision is not None and view.decision["decision"] == "scheduled"
    assert view.visit is not None and view.visit["status"] == "confirmed"
    assert view.details is not None and view.details["landmark"] == "railway station"

    # Input after the end changes nothing.
    assert runner.send_input(view.call_id, key("2")) == view
    assert runner.get_call(view.call_id) == view


def test_a_call_continues_in_a_new_graph(ai: StubAI) -> None:
    """After a restart the graph object is new, and the call comes back from PostgreSQL."""
    call_id = runner.start_call("C101").call_id
    runner.send_input(call_id, key("1"))
    runner._open_graph.cache_clear()
    view = runner.get_call(call_id)
    assert view is not None and view.awaiting == "details"
    ai.turns = [turn(**FULL)]
    assert runner.send_input(call_id, speech()).finished


def test_two_tabs_answering_at_once_count_as_one_answer(
    ai: StubAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    call_id = runner.start_call("C101").call_id
    both_ready = threading.Barrier(2, timeout=30)
    real_lock = runner._call_lock

    def lock_together(locked_call: str) -> Any:
        both_ready.wait()  # Both tabs have seen the same question by now.
        return real_lock(locked_call)

    monkeypatch.setattr(runner, "_call_lock", lock_together)
    with ThreadPoolExecutor(2) as pool:
        tabs = [pool.submit(runner.send_input, call_id, key(value)) for value in ("7", "8")]
        views = [tab.result(timeout=60) for tab in tabs]
    assert views[0] == views[1]
    assert [line["speaker"] for line in views[0].transcript] == ["agent", "customer", "agent"]
    assert count("call_responses") == 1

    # The lock is free again, and a later answer works.
    monkeypatch.setattr(runner, "_call_lock", real_lock)
    assert runner.send_input(call_id, key("2")).finished


def test_a_step_interrupted_by_a_crash_is_finished_first(
    ai: StubAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    call_id = runner.start_call("C101").call_id

    class Crash(BaseException):
        """Like a killed process: no error handling in the graph can catch it."""

    def crash(*_: object, **__: object) -> None:
        raise Crash

    with monkeypatch.context() as patch:
        patch.setattr(detail_agent, "continue_call", crash)
        with pytest.raises(Crash):
            runner.send_input(call_id, key("1"))
    view = runner.get_call(call_id)
    assert view is not None and not view.finished and view.awaiting is None

    view = runner.send_input(call_id, key("2"))
    assert view.finished and view.decision is not None
    assert view.decision["decision"] == "cancelled"
    assert count("call_responses") == 2


def test_unknown_customer_and_unknown_call() -> None:
    with pytest.raises(ValueError, match="C999"):
        runner.start_call("C999")
    assert runner.get_call("missing") is None
    assert runner.get_call_log("missing") is None
    with pytest.raises(ValueError, match="not found"):
        runner.send_input("missing", key("1"))


def test_a_script_that_ends_early_hangs_up(ai: StubAI) -> None:
    view = runner.run_scripted_call("C101", [key("3")])
    assert view.finished
    assert view.transcript[-1]["input_type"] == "hangup"
    assert view.decision is not None and view.decision["decision"] == "human_handoff"
    # Extra lines after the end of the call are ignored.
    view = runner.run_scripted_call("C102", [key("2"), key("1")])
    assert view.visit is not None and view.visit["status"] == "cancelled"


def test_saved_calls_newest_first(ai: StubAI) -> None:
    first = runner.run_scripted_call("C102", [key("2")])
    second = runner.run_scripted_call("C106", [CustomerInput(type=InputType.NO_ANSWER)])
    calls = runner.list_calls()
    assert [call["call_id"] for call in calls] == [second.call_id, first.call_id]
    assert set(calls[0]) == {
        "call_id", "customer_id", "customer_name", "decision", "reason", "finished_at",
    }  # fmt: skip
    assert (calls[0]["customer_name"], calls[0]["decision"]) == ("Fatima Khan", "no_answer")
    assert len(runner.list_calls(limit=1)) == 1
    log = runner.get_call_log(first.call_id)
    assert log is not None and log["execution_logs"][-1]["node"] == "persistence"


@pytest.mark.usefixtures("mongo_down")
def test_saved_calls_can_be_read_without_mongodb(ai: StubAI) -> None:
    view = runner.run_scripted_call("C102", [key("2")])
    assert view.error is None
    assert runner.list_calls()[0]["call_id"] == view.call_id
    log = runner.get_call_log(view.call_id)
    assert log is not None and log["decision"] == "cancelled"


def test_postgres_down_gives_a_safe_message(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object, **__: object) -> None:
        raise psycopg.OperationalError("host=secret-host user=secret")

    monkeypatch.setattr(runner._graph(), "get_state", fail)
    with pytest.raises(DatabaseUnavailableError) as caught:
        runner.get_call("any")
    assert "secret" not in str(caught.value)


class FakeClient(langsmith.Client):
    """Collects runs instead of sending them to LangSmith."""

    def __init__(self) -> None:
        super().__init__(api_key="fake", auto_batch_tracing=False)
        self.seen: dict[UUID, dict[str, Any]] = {}

    def create_run(self, name: str, inputs: Any, run_type: Any, **run: Any) -> None:
        self.seen[run["id"]] = {"name": name, **run}

    def update_run(self, run_id: Any, **run: Any) -> None:
        self.seen.setdefault(run_id, {}).update(run)


def test_a_scripted_call_is_one_trace(ai: StubAI, monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeClient()
    with langsmith.tracing_context(enabled=True, client=client):
        runner.run_scripted_call("C101", [key("7"), key("2")], trace_name="Cancel")
    roots = [run for run in client.seen.values() if run.get("parent_run_id") is None]
    assert [run["name"] for run in roots] == ["Cancel"]
    assert {run["trace_id"] for run in client.seen.values() if "trace_id" in run} == {
        roots[0]["id"]
    }
    names = [run.get("name") for run in client.seen.values()]
    assert names.count("call_workflow") == 3  # The start and two replies.
    assert "scheduling_tool" in names


@pytest.fixture
def agent_variables(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Send traces to an agent, although an old project is still set."""
    settings = get_settings().model_copy(
        update={
            "langsmith_tracing": True,
            "langsmith_api_key": SecretStr("fake"),
            "langsmith_agent_id": "voice-agent",
            "langsmith_agent_environment": "local",
        }
    )
    with monkeypatch.context() as patch:
        for name in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_ENDPOINT"):
            patch.setenv(name, "")
        for name in (*config.AGENT_VARIABLES, *config.PROJECT_VARIABLES, "LANGSMITH_WORKSPACE_ID"):
            patch.setenv(name, "old-value")
        assert config.export_langsmith_environment(settings)
        yield
    config._forget_langsmith_values()


@pytest.mark.usefixtures("agent_variables")
@pytest.mark.parametrize("scripted", [True, False])
def test_every_run_has_the_thread_id_and_goes_to_the_agent(
    scripted: bool, ai: StubAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    def ask_fake_model(text: str, **_: Any) -> CustomerTurn:
        FakeListChatModel(responses=["ok"]).invoke(text)  # A model run inside a node
        return turn(Intent.ASK_QUESTION, customer_question="How much is it?")

    def no_index() -> None:
        raise RuntimeError("No index in this test.")

    monkeypatch.setattr(extraction, "extract_turn", ask_fake_model)
    # The real function, which LangSmith traces with its own decorator and not through LangChain.
    monkeypatch.setattr("app.rag.answer_question", answer.answer_question)
    monkeypatch.setattr(answer, "open_index", no_index)

    client = FakeClient()
    script = [key("1"), speech("How much is it?")]
    with langsmith.tracing_context(enabled=True, client=client):
        if scripted:
            view = runner.run_scripted_call("C108", script)
        else:
            view = runner.start_call("C108")
            for item in script:
                view = runner.send_input(view.call_id, item)

    runs = [run for run in client.seen.values() if "name" in run]
    names = {run["name"] for run in runs}
    assert {"call_workflow", "detail_agent", "FakeListChatModel", "search_knowledge"} <= names
    assert ("Call to C108" in names) is scripted
    expected = {
        "thread_id": view.call_id,
        "call_id": view.call_id,
        "customer_id": "C108",
        "gemini_model": get_settings().gemini_model,
    }
    for run in runs:
        metadata = run["extra"]["metadata"]
        assert {name: metadata.get(name) for name in expected} == expected, run["name"]
        assert "00000" not in str(metadata)  # Every demo phone number contains this.
        assert run["address"] == agent_address("voice-agent", "local"), run["name"]
        assert run.get("session_name") is None and run.get("project_name") is None


# --- Batch -----------------------------------------------------------------------------------

# customer: (visit status, decision, slot, needs a person)
EXPECTED_ROWS = {
    "C101": ("confirmed", "scheduled", "09:00-11:00", False),
    "C102": ("cancelled", "cancelled", None, False),
    "C103": ("rescheduled", "scheduled", "14:00-16:00", False),
    "C104": ("under_review", "human_handoff", "11:00-13:00", True),
    "C105": ("confirmed", "scheduled", "14:00-16:00", False),
    "C106": ("pending_confirmation", "no_answer", "11:00-13:00", False),
    "C107": ("rescheduled", "scheduled", "16:00-18:00", False),
    "C108": ("confirmed", "human_handoff", "14:00-16:00", True),
    "C109": ("under_review", "human_handoff", "16:00-18:00", True),
    "C110": ("pending_confirmation", "opted_out", "16:00-18:00", False),
}
EXPECTED_BOARD = {
    "09:00-11:00": ["C101", "C111", "C113"],
    "11:00-13:00": ["C104", "C106", "C112"],
    "14:00-16:00": ["C105", "C108", "C103"],
    "16:00-18:00": ["C109", "C110", "C107"],
}


def script_answers() -> dict[str, CustomerTurn]:
    """What Gemini should understand from the lines in data/batch_script.json."""
    lines = {
        call.customer_id: [item.value or "" for item in call.inputs if item.type == "speech"]
        for call in batch.load_script()
    }
    unclear: dict[str, Any] = {"slot_is_ambiguous": True, "is_clear": False, "needs_human": True}
    ro = {"problem": "water_leak", "landmark": "Bopal lake"}
    return {
        lines["C101"][0]: turn(problem="cooling_issue", landmark="Navrangpura bus stand"),
        lines["C103"][0]: turn(
            Intent.RESCHEDULE, problem="not_heating", landmark="Maninagar railway station",
            preferred_slot="afternoon", language="Hindi",
        ),
        lines["C105"][0]: turn(problem="cooling_issue", landmark="temple", language="Hindi"),
        lines["C107"][0]: turn(Intent.RESCHEDULE, preferred_slot="09:00-11:00", **ro),
        lines["C107"][1]: turn(Intent.ACCEPT_OFFER, preferred_slot="16:00-18:00"),
        lines["C108"][0]: turn(
            Intent.ASK_QUESTION, customer_question="How much does compressor replacement cost?"
        ),
        lines["C109"][0]: turn(preferred_slot="after_lunch", **unclear),
    }  # fmt: skip


@pytest.fixture
def batch_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = script_answers()

    def extract_turn(text: str, **_: Any) -> CustomerTurn:
        return answers[text]

    def answer_question(question: str, language: str | None = None) -> RagResult:
        return not_answered()

    monkeypatch.setattr(extraction, "extract_turn", extract_turn)
    monkeypatch.setattr(detail_agent.extraction, "extract_turn", extract_turn)
    monkeypatch.setattr("app.rag.answer_question", answer_question)
    monkeypatch.setattr(batch, "get_settings", lambda: replace_pause(0))


def replace_pause(seconds: float) -> Any:
    return get_settings().model_copy(update={"batch_pause_seconds": seconds})


def check_final_board(rows: list[BatchRow]) -> None:
    visits = {row["customer_id"]: row for row in queries.list_customers()}
    actual = {
        row.customer_id: (
            row.visit_status, row.decision, visits[row.customer_id]["slot"], row.needs_human,
        )
        for row in rows
    }  # fmt: skip
    assert actual == EXPECTED_ROWS
    assert {row.state for row in rows} == {"done"}
    assert {row.error for row in rows} == {None}

    board = queries.schedule_board()
    for slot, customers in EXPECTED_BOARD.items():
        places = [technician["slots"][slot] for technician in board]
        assert [place and place["customer_id"] for place in places] == customers
    for customer_id in ("C111", "C112", "C113"):
        assert visits[customer_id]["status"] == "pending_confirmation"
    assert [row["customer_id"] for row in queries.waiting_list_rows()] == ["C114"]
    assert {case["customer_id"] for case in handoffs.list_handoffs()} == {"C104", "C108", "C109"}
    assert handoffs.list_handoffs()[0]["customer_id"] == "C104"  # Urgent first
    assert visits["C110"]["do_not_call"]
    assert outbox.list_undelivered() == []


@pytest.mark.usefixtures("batch_ai")
def test_batch_ends_with_the_planned_board() -> None:
    seen: list[tuple[str, str]] = []
    rows = batch.run_batch(lambda row: seen.append((row.customer_id, row.state)))
    check_final_board(rows)
    assert seen[:2] == [("C101", "running"), ("C101", "done")]
    assert len(seen) == 20
    status = batch.batch_status()
    assert not status.running and status.finished_at is not None


@pytest.mark.live
def test_batch_with_the_real_ai() -> None:
    rows = batch.run_batch(
        lambda row: print(row.customer_id, row.state, row.visit_status, row.reason, row.details)
    )
    check_final_board(rows)


def test_the_script_covers_the_ten_customers_and_names_no_extra_time() -> None:
    script = batch.load_script()
    assert [call.customer_id for call in script] == [f"C{number}" for number in range(101, 111)]
    for call in script:
        if call.customer_id in ("C101", "C105"):
            said = " ".join(item.value or "" for item in call.inputs if item.type == "speech")
            for word in ("morning", "afternoon", "evening", "baje", "बजे", "सुबह", "दोपहर", "शाम"):
                assert word not in said


@pytest.mark.usefixtures("batch_ai")
def test_one_failing_customer_does_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    real = runner.run_scripted_call

    def fail_for_one(customer_id: str, inputs: list[CustomerInput]) -> runner.CallView:
        if customer_id == "C102":
            raise RuntimeError("password=hunter2")
        if customer_id not in ("C101", "C106"):
            return replace(done, customer_id=customer_id)  # Keeps this test short.
        return real(customer_id, inputs)

    done = real("C106", [CustomerInput(type=InputType.NO_ANSWER)])
    monkeypatch.setattr(runner, "run_scripted_call", fail_for_one)
    rows = batch.run_batch()
    assert [row.state for row in rows] == ["done", "failed", *["done"] * 8]
    assert rows[1].error == "Unexpected problem (RuntimeError)."


@pytest.mark.usefixtures("batch_ai")
def test_background_batch_blocks_a_second_start_and_a_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release = threading.Event()
    view = runner.run_scripted_call("C106", [CustomerInput(type=InputType.NO_ANSWER)])

    def wait_then_finish(customer_id: str, inputs: list[CustomerInput]) -> runner.CallView:
        assert release.wait(30)
        return view

    monkeypatch.setattr(runner, "run_scripted_call", wait_then_finish)
    assert batch.start_batch()
    try:
        assert not batch.start_batch()
        with pytest.raises(BatchRunningError):
            batch.reset_demo()
        with pytest.raises(BatchRunningError):
            batch.run_batch()
        while not batch.batch_status().rows:
            time.sleep(0.05)
        copy = batch.batch_status()
        copy.rows[0].state = "changed by the reader"
        assert batch.batch_status().rows[0].state != "changed by the reader"
    finally:
        release.set()
    while batch.batch_status().running:
        time.sleep(0.05)
    assert {row.state for row in batch.batch_status().rows} == {"done"}
    batch.reset_demo()
    assert batch.batch_status().rows == []


def test_a_failed_reset_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> None:
        raise DatabaseUnavailableError("MongoDB is not reachable.")

    monkeypatch.setattr(seed, "reset_demo_data", fail)
    assert batch.start_batch()
    while batch.batch_status().running:
        time.sleep(0.05)
    assert batch.batch_status().error == "MongoDB is not reachable."
    with pytest.raises(RuntimeError, match="not reachable"):
        batch.run_batch()
    with pytest.raises(DatabaseUnavailableError):
        batch.reset_demo()
    assert not batch.batch_status().running
