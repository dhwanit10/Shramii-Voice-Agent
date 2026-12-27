"""Every page of the console with stubbed services. No database is opened and Gemini is not used."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime
from threading import Thread
from types import SimpleNamespace
from typing import Any

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from app import config, rag
from app.db import mongo, outbox, postgres
from app.db.common import DatabaseUnavailableError, HealthStatus
from app.db.outbox import DeliveryResult
from app.rag import IndexStatus
from app.rag.answer import MAX_DISTANCE
from app.schemas import CustomerInput, InputType, RagResult, RagSource
from app.services import handoffs, queries, scheduling, status, voice
from app.services.handoffs import HandoffResult
from app.services.scheduling import ResultCode, ReviewAction
from app.services.status import SystemStatus
from app.simulation import batch, runner
from ui import components, shared
from ui.views.call import Job

DAY = date(2030, 1, 7)
NOW = datetime(2030, 1, 6, 4, 30, tzinfo=UTC)  # 10:00 in India
SLOTS = ("09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00")
ATTACK = "<script>alert('x')</script>"
PAGES = ("dashboard", "call", "batch", "schedule", "cases", "ask", "logs")
DOWN = "PostgreSQL is not reachable."


def visit(customer_id: str, name: str, slot: str | None, **changes: Any) -> dict[str, Any]:
    return {
        "customer_id": customer_id,
        "customer": name,
        "phone": "+91 00000 00001",
        "address": "1 Test Street",
        "preferred_language": "English",
        "do_not_call": False,
        "visit_id": int(customer_id[1:]),
        "service_date": DAY,
        "appliance": "washing machine",
        "problem": "cooling_issue",
        "landmark": None,
        "status": "pending_confirmation",
        "needs_human": False,
        "slot": slot,
        "technician_id": "T1",
        "technician": "Tech One",
        **changes,
    }


def case(call_id: str, **changes: Any) -> dict[str, Any]:
    return {
        "call_id": call_id,
        "customer_id": "C1",
        "customer_name": f"Customer {call_id}",
        "visit_id": 1,
        "appliance": "refrigerator",
        "problem": "burning_smell",
        "priority": "normal",
        "reason": "The time was not clear.",
        "transcript": [{"speaker": "customer", "text": ATTACK, "input_type": "speech"}],
        "next_action": "Call the customer back.",
        "status": "pending",
        "created_at": NOW,
        "sync_pending": False,
        **changes,
    }


class World:
    """The stubbed services: what they return, and what the pages asked them to do."""

    def __init__(self) -> None:
        self.system = SystemStatus(
            postgres=HealthStatus(True, "ok"),
            mongo=HealthStatus(True, "ok"),
            google_ready=True,
            tracing_on=True,
            tracing_destination="agent test-agent (local)",
            service_date=DAY,
            expected_date=DAY,
        )
        self.customers = [
            visit("C1", "First Person", SLOTS[0]),
            visit("C2", "Second Person", SLOTS[1], do_not_call=True),
            visit("C3", "Waiting Person", None, visit_id=None, status=None),
            visit("C4", "Moved Up", SLOTS[2]),
            visit("C5", "Gone Person", None, status="cancelled"),
        ]
        self.cases: list[dict[str, Any]] = []
        self.calls: dict[str, runner.CallView] = {}
        self.batch = batch.BatchStatus(
            running=False, started_at=None, finished_at=None, rows=[], error=None
        )
        self.sent: list[CustomerInput] = []
        self.done: list[tuple[Any, ...]] = []
        self.refusal: ResultCode | None = None
        self.send_error: Exception | None = None

    # --- calls ---

    def view(self, call_id: str, **changes: Any) -> runner.CallView:
        values: dict[str, Any] = {
            "call_id": call_id,
            "customer_id": "C1",
            "finished": False,
            "awaiting": "menu",
            "transcript": [
                {"speaker": "agent", "text": "Press 1, 2 or 3.", "input_type": None, "at": NOW}
            ],
            "details": None,
            "decision": None,
            "visit": None,
            "offered_slots": [],
            "execution_logs": [
                {
                    "node": "calling_agent",
                    "status": "done",
                    "started_at": NOW.isoformat(),
                    "duration_ms": 12,
                    "input": {"value": ATTACK},
                    "output": {"awaiting": "menu"},
                    "state_change": {"visit_status": "confirmed"},
                    "error": None,
                }
            ],
            "current_node": "wait_for_customer",
            "needs_human": False,
            "error": None,
            **changes,
        }
        self.calls[call_id] = runner.CallView(**values)
        return self.calls[call_id]

    def start_call(self, customer_id: str) -> runner.CallView:
        self.done.append(("start", customer_id))
        return self.view(f"call-{len(self.calls) + 1}", customer_id=customer_id)

    def send_input(self, call_id: str, entry: CustomerInput) -> runner.CallView:
        if self.send_error:
            raise self.send_error
        self.sent.append(entry)
        lines = [
            *self.calls[call_id].transcript,
            {"speaker": "customer", "text": entry.value, "input_type": entry.type, "at": NOW},
            {"speaker": "agent", "text": "Thank you.", "input_type": None, "at": NOW},
        ]
        ended = entry.type in (InputType.HANGUP, InputType.NO_ANSWER)
        decision = {
            "customer_id": "C1",
            "decision": "no_answer",
            "priority": "normal",
            "reason": "Nobody answered.",
        }
        return self.view(
            call_id, transcript=lines, finished=ended, decision=decision if ended else None
        )

    # --- people ---

    def result(self, call_id: str) -> HandoffResult:
        if self.refusal:
            return HandoffResult(False, self.refusal, "refused", call_id)
        return HandoffResult(True, ResultCode.DONE, "Done as asked.", call_id)

    def assign(self, call_id: str, name: str) -> HandoffResult:
        self.done.append(("assign", call_id, name))
        return self.result(call_id)

    def resolve(
        self, call_id: str, action: ReviewAction, slot: str | None, *, resolved_by: str
    ) -> HandoffResult:
        self.done.append(("resolve", call_id, action, slot, resolved_by))
        return self.result(call_id)

    # --- schedule ---

    def rows(self, technician_id: str | None = None, state: Any = None) -> list[dict[str, Any]]:
        return [
            row
            for row in self.customers
            if row["slot"]
            and technician_id in (None, row["technician_id"])
            and state in (None, row["status"])
        ]

    def board(self) -> list[dict[str, Any]]:
        booked = {row["slot"]: row for row in self.rows()}
        return [
            {
                "technician_id": "T1",
                "technician": "Tech One",
                "slots": {slot: booked.get(slot) for slot in SLOTS},
            }
        ]

    def metrics(self) -> dict[str, Any]:
        return {
            "total_visits": 31,
            "confirmed": 32,
            "cancelled": 33,
            "rescheduled": 34,
            "no_answer": 35,
            "waiting_list_customers": 36,
            "human_cases": 37,
            "technicians_available": 38,
            "call_outcomes": {"scheduled": 2, "no_answer": 1},
            "workload": [{"technician": "Tech One", "booked": 3, "free": 1}],
        }

    def start_batch(self) -> bool:
        self.done.append(("batch",))
        return True

    def reset(self) -> None:
        if self.batch.running:
            raise RuntimeError("running")
        self.done.append(("reset",))


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    stub = World()

    def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("A page tried to open a real database.")

    for module, name in (
        (postgres, "get_engine"),
        (mongo, "get_mongo_database"),
        (outbox, "deliver_pending"),
    ):
        monkeypatch.setattr(module, name, forbidden)
    replacements: list[tuple[object, dict[str, object]]] = [
        (config, {"export_langsmith_environment": lambda: False}),
        (
            status,
            {
                "get_status": lambda: stub.system,
                "check_now": lambda: stub.system,
                "sync_documents": lambda: DeliveryResult(0, 0, None),
            },
        ),
        (
            queries,
            {
                "dashboard_metrics": stub.metrics,
                "schedule_board": stub.board,
                "schedule_rows": stub.rows,
                "list_customers": lambda: stub.customers,
                "waiting_list_rows": lambda: [
                    {
                        "customer": "Waiting Person",
                        "appliance": "microwave",
                        "preferred_slot": SLOTS[1],
                        "waiting_since": NOW,
                        "do_not_call": False,
                    }
                ],
            },
        ),
        (
            handoffs,
            {
                "list_handoffs": lambda: stub.cases,
                "assign_handoff": stub.assign,
                "resolve_handoff": stub.resolve,
            },
        ),
        (scheduling, {"free_slots": lambda day: [scheduling.Slot.SLOT_16]}),
        (
            runner,
            {
                "start_call": stub.start_call,
                "send_input": stub.send_input,
                "get_call": lambda call_id: stub.calls.get(call_id),
                "list_calls": lambda limit=50: [
                    {
                        "call_id": key,
                        "customer_id": view.customer_id,
                        "customer_name": "First Person",
                        "decision": "human_handoff",
                        "reason": "Price unknown.",
                        "finished_at": NOW,
                    }
                    for key, view in stub.calls.items()
                ],
                "get_call_log": lambda call_id: {
                    "call_id": call_id,
                    "customer_id": "C1",
                    "decision": "human_handoff",
                    "priority": "urgent",
                    "reason": "Price unknown.",
                    "handoff": {"reason": "Price unknown."},
                    "extracted_details": {"problem": "noise"},
                    "transcript": stub.calls[call_id].transcript,
                    "execution_logs": [
                        *stub.calls[call_id].execution_logs,
                        {"node": "rag_tool", "status": "failed", "error": "Search failed."},
                    ],
                },
            },
        ),
        (
            batch,
            {
                "start_batch": stub.start_batch,
                "batch_status": lambda: stub.batch,
                "reset_demo": stub.reset,
            },
        ),
        (
            rag,
            {
                "answer_question": lambda question: RagResult(
                    answer=f"No price for {ATTACK}.",
                    answered=False,
                    needs_human=True,
                    sources=[
                        RagSource(source="faq.md", item_id="faq-1", text="Near\nBody", score=0.2),
                        RagSource(source="faq.md", item_id="faq-2", text="Far\nBody", score=0.6),
                        RagSource(
                            source="faq.md", item_id="faq-3", text="Edge\nBody", score=MAX_DISTANCE
                        ),
                    ],
                ),
                "index_status": lambda: IndexStatus(
                    ready=True, message="The index is ready.", documents=7, embedding_model="m"
                ),
            },
        ),
    ]
    for target, functions in replacements:
        for name, function in functions.items():
            monkeypatch.setattr(target, name, function)
    st.cache_resource.clear()
    yield stub
    st.cache_resource.clear()


def page_script(name: str) -> None:
    import importlib

    from ui import shared

    shared.sidebar()
    shared.safe(importlib.import_module(f"ui.views.{name}").render)()


def open_page(name: str) -> AppTest:
    return check(AppTest.from_function(page_script, args=(name,), default_timeout=30).run())


def check(at: AppTest) -> AppTest:
    assert not at.exception
    assert "Something went wrong here" not in words(at)
    return at


def words(at: AppTest) -> str:
    return "\n".join(item.proto.body for item in at.get("html")) + "\n".join(
        item.value for item in at.markdown
    )


def click(at: AppTest, key: str) -> AppTest:
    return check(at.button(key=key).click().run())


def call(world: World) -> AppTest:
    return click(open_page("call"), "start-call")


def change(world: World, **values: Any) -> None:
    world.system = replace(world.system, **values)


# --- Every page in every state -------------------------------------------------------------------


def test_main_script_opens_the_dashboard(world: World) -> None:
    at = check(AppTest.from_file("../ui/main.py", default_timeout=30).run())
    assert "Tomorrow&#x27;s visits" in words(at)


@pytest.mark.parametrize("page", PAGES)
def test_page_opens_with_data(world: World, page: str) -> None:
    world.view("old", finished=True)
    world.cases = [case("k1"), case("k2", status="resolved", resolution="confirm")]
    at = open_page(page)
    assert "sh-head" in words(at)
    assert ATTACK not in words(at)


@pytest.mark.parametrize("page", PAGES)
def test_page_opens_without_data(world: World, page: str) -> None:
    world.customers = []
    change(world, service_date=None)
    at = open_page(page)
    assert "No visits are loaded" in words(at)


@pytest.mark.parametrize("page", PAGES)
def test_postgres_down_shows_a_banner_and_no_traceback(world: World, page: str) -> None:
    change(world, postgres=HealthStatus(False, DOWN), service_date=None)
    text = words(open_page(page))
    assert DOWN in text
    assert page == "ask" or "Nothing to show yet" in text


@pytest.mark.parametrize("page", PAGES)
def test_mongo_down_leaves_every_page_working(world: World, page: str) -> None:
    change(world, mongo=HealthStatus(False, "MongoDB is not reachable."))
    text = words(open_page(page))
    assert "MongoDB is not connected" in text
    assert "Nothing to show yet" not in text


@pytest.mark.parametrize("page", ["call", "batch", "ask", "logs"])
def test_missing_key_and_tracing_off(world: World, page: str) -> None:
    change(world, google_ready=False, tracing_on=False)
    text = words(open_page(page))
    assert "The Gemini key is missing" in text
    assert "Tracing is off" in text
    assert "set LANGSMITH_API_KEY and LANGSMITH_TRACING" in text


def test_wrong_agent_settings_are_explained(world: World) -> None:
    change(world, tracing_on=False, tracing_problem="Set both or neither in .env.")
    text = words(open_page("logs"))
    assert "Tracing is off" in text
    assert "Set both or neither in .env." in text


def test_tracing_on_and_old_data_are_announced(world: World) -> None:
    change(world, service_date=date(2029, 12, 31))
    text = words(open_page("logs"))
    assert "agent test-agent (local)" in text
    assert "These visits are for Monday 31 December, not tomorrow" in text


def test_database_failing_while_a_page_loads(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object) -> None:
        raise DatabaseUnavailableError(DOWN)

    for name in ("dashboard_metrics", "schedule_board", "list_customers"):
        monkeypatch.setattr(queries, name, fail)
    for page in ("dashboard", "schedule", "call"):
        text = words(open_page(page))
        assert "This part could not be loaded" in text and DOWN in text


def test_unexpected_error_hides_its_details(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> None:
        raise RuntimeError("secret detail")

    monkeypatch.setattr(queries, "schedule_board", fail)
    at = AppTest.from_function(page_script, args=("schedule",), default_timeout=30).run()
    assert not at.exception
    assert "Something went wrong here" in words(at) and "secret detail" not in words(at)


# --- Dashboard and schedule ----------------------------------------------------------------------


def test_dashboard_shows_all_eight_figures(world: World) -> None:
    text = words(open_page("dashboard"))
    for number in range(31, 39):
        assert f">{number}</dd>" in text
    assert "Call outcomes" in text and "Technician workload" in text and "1 place free" in text


def test_schedule_filters(world: World) -> None:
    world.customers[3]["status"] = "confirmed"
    at = open_page("schedule")
    assert "Moved Up" in table(at) and "First Person" in table(at)
    at.selectbox(key="schedule-status").select("confirmed").run()
    assert "Moved Up" in table(at) and "First Person" not in table(at)
    at.selectbox(key="schedule-status").select("rescheduled").run()
    assert "No visits match" in words(check(at))


def table(at: AppTest) -> str:
    return next(item.proto.body for item in at.get("html") if "sh-table" in item.proto.body)


# --- Call a customer -----------------------------------------------------------------------------


def test_only_customers_with_a_visit_can_be_chosen(world: World) -> None:
    options = open_page("call").selectbox(key="customer").options
    assert options == [
        "First Person (C1)",
        "Second Person (C2)",
        "Moved Up (C4)",
        "Gone Person (C5)",
    ]


def test_do_not_call_customer_shows_why(world: World) -> None:
    at = open_page("call")
    at.selectbox(key="customer").select("C2").run()
    assert "This customer cannot be called" in words(at) and "no more automated" in words(at)
    assert at.button(key="start-call").disabled


def test_call_from_start_to_hang_up(world: World) -> None:
    at = open_page("call")
    assert at.button(key="dial-call-1").disabled and at.text_input(key="reply").disabled
    click(at, "start-call")
    assert world.done == [("start", "C1")]
    assert at.session_state["call_id"] == "call-1"
    assert at.query_params["call"] == "call-1"
    assert at.selectbox(key="customer").disabled and at.button(key="start-call").disabled

    click(at, "dial-call-7")
    at.text_input(key="reply").input("  मशीन आवाज़ करती है ")
    check(send_button(at).click().run())
    assert [(entry.type, entry.value) for entry in world.sent] == [
        ("dtmf", "7"),
        ("speech", "मशीन आवाज़ करती है"),
    ]
    assert at.text_input(key="reply").value == ""

    click(at, "hang-up")
    assert world.sent[-1].type == InputType.HANGUP
    assert "Call ended" in words(at) and "Nobody answered." in words(at)
    for key in ("dial-call-1", "no-answer", "hang-up"):
        assert at.button(key=key).disabled
    assert at.button(key="start-call").label == "Call again"


def send_button(at: AppTest) -> Any:
    return next(button for button in at.button if button.label == "Send reply")


def test_double_click_sends_once(world: World) -> None:
    at = call(world)
    click(at, "dial-call-1")
    click(at, "dial-call-1")
    assert len(world.sent) == 1


def test_a_job_that_is_redrawn_while_running_runs_once() -> None:
    runs: list[int] = []

    def work() -> None:
        time.sleep(0.1)
        runs.append(1)

    job = Job("input", work)
    threads = [Thread(target=job.run) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert runs == [1] and job.done


def test_reload_continues_the_call(world: World) -> None:
    world.view("saved", customer_id="C4")
    at = AppTest.from_function(page_script, args=("call",), default_timeout=30)
    at.query_params["call"] = "saved"
    check(at.run())
    assert at.selectbox(key="customer").value == "C4" and "On the call" in words(at)


def test_unknown_call_is_forgotten(world: World) -> None:
    at = AppTest.from_function(page_script, args=("call",), default_timeout=30)
    at.query_params["call"] = "gone"
    check(at.run())
    assert "That call is no longer saved" in words(at) and "call" not in at.query_params


def test_failed_reply_keeps_the_text(world: World) -> None:
    at = call(world)
    world.send_error = DatabaseUnavailableError(DOWN)
    at.text_input(key="reply").input("It is noisy")
    check(send_button(at).click().run())
    assert "That did not work" in words(at) and DOWN in words(at)
    assert at.text_input(key="reply").value == "It is noisy"
    assert not at.button(key="hang-up").disabled


def test_empty_reply_is_not_sent(world: World) -> None:
    at = call(world)
    check(send_button(at).click().run())
    assert world.sent == [] and "Type a reply first." in words(at)


def test_example_fills_the_box_without_sending(world: World) -> None:
    at = click(call(world), "example-1")
    assert at.text_input(key="reply").value and world.sent == []


def test_offered_times_are_shown(world: World) -> None:
    at = call(world)
    world.view("call-1", awaiting="offer", offered_slots=[SLOTS[2], SLOTS[3]])
    assert "Offered: 14:00\u201316:00 or 16:00\u201318:00." in words(check(at.run()))


# --- Voice ---------------------------------------------------------------------------------------


def test_replies_are_read_aloud_only_when_asked(world: World) -> None:
    at = call(world)
    assert "speechSynthesis" not in words(at)
    check(at.toggle(key="aloud").set_value(True).run())
    assert "Press 1, 2 or 3." in words(at) and "speechSynthesis.speak" in words(at)


def test_spoken_text_cannot_close_the_script(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(components.st, "html", lambda body, **options: sent.append(body))
    components.speak("नमस्ते </script><script>alert(1)</script>", "x-1")
    assert sent[0].count("<") == 2  # Only the real opening and closing tags.
    assert '"hi-IN"' in sent[0]


def test_transcribe(monkeypatch: pytest.MonkeyPatch) -> None:
    reply = SimpleNamespace(text=" मशीन  आवाज़ करती है\n")
    model = SimpleNamespace(invoke=lambda messages: reply)
    monkeypatch.setattr(voice, "get_chat_model", lambda: model)
    assert voice.transcribe(b"sound") == "मशीन आवाज़ करती है"

    reply.text = voice.NO_SPEECH
    with pytest.raises(voice.VoiceError, match="No speech"):
        voice.transcribe(b"sound")
    with pytest.raises(voice.VoiceError, match="empty"):
        voice.transcribe(b"")


def test_transcribe_hides_the_provider_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(messages: object) -> None:
        raise RuntimeError("key=abc123")

    monkeypatch.setattr(voice, "get_chat_model", lambda: SimpleNamespace(invoke=fail))
    with pytest.raises(voice.VoiceError) as error:
        voice.transcribe(b"sound")
    assert "abc123" not in str(error.value)


# --- Call everyone and reset ---------------------------------------------------------------------


def test_batch_needs_a_confirmation(world: World) -> None:
    at = click(open_page("batch"), "batch-open")
    assert world.done == []
    click(at, "batch-confirm")
    assert world.done == [("batch",)]


def test_batch_progress_and_results(world: World) -> None:
    values: dict[str, Any] = {
        "call_id": None,
        "call_outcome": None,
        "visit_status": None,
        "details": None,
        "decision": None,
        "reason": None,
        "needs_human": False,
        "error": None,
    }
    finished = {
        "call_outcome": "human_handoff",
        "visit_status": "under_review",
        "details": {"appliance": "geyser", "problem": "burning_smell", "landmark": None},
        "decision": "human_handoff",
        "reason": "A burning smell was reported.",
        "needs_human": True,
    }
    world.batch.running = True
    world.batch.rows = [
        batch.BatchRow(
            customer_id="C1", customer_name="First", state="done", **{**values, **finished}
        ),
        batch.BatchRow(customer_id="C2", customer_name="Second", state="running", **values),
    ]
    at = open_page("batch")
    text = words(at)
    assert at.button(key="batch-open").disabled
    assert "Geyser, burning smell" in text and "Needs a person" in text and "Under review" in text
    assert "A burning smell was reported." in text and "On the call" in text


def test_reset_needs_a_confirmation(world: World) -> None:
    at = click(call(world), "reset-open")
    click(at, "reset-cancel")
    assert ("reset",) not in world.done
    click(at, "reset-open")
    world.calls.clear()
    click(at, "reset-confirm")
    assert world.done[-1] == ("reset",)
    assert "The demo data was reset" in words(at) and "call_id" not in at.session_state


def test_reset_is_refused_while_calls_run(world: World) -> None:
    world.batch.running = True
    at = click(open_page("schedule"), "reset-open")
    assert "Wait until all calls have finished" in words(at)
    assert "reset-confirm" not in [button.key for button in at.button]


# --- Cases for a person --------------------------------------------------------------------------


def test_cases_filter_and_honest_labels(world: World) -> None:
    world.cases = [
        case("k1", priority="urgent", sync_pending=True),
        case("k2", status="assigned", assigned_to="Asha"),
        case("k3", status="resolved", resolution="reschedule", resolution_slot=SLOTS[3]),
    ]
    at = open_page("cases")
    text = words(at)
    assert text.index("Customer k1") < text.index("Customer k2") and "Customer k3" not in text
    assert "Waiting for a person" in text and "Sync pending" in text and "Assigned to Asha" in text
    assert "1 case has not reached MongoDB yet" in text

    at.segmented_control(key="status-filter").set_value("Resolved").run()
    text = words(check(at))
    assert "Customer k3" in text and "Customer k1" not in text
    assert "Moved to a new time: 16:00\u201318:00" in text


def test_assign_a_case(world: World) -> None:
    world.cases = [case("k1")]
    at = open_page("cases")
    check(assign_button(at).click().run())
    assert world.done == [] and "Enter a name first" in words(at)
    at.text_input(key="assign-name-k1").input("Asha")
    check(assign_button(at).click().run())
    assert world.done == [("assign", "k1", "Asha")] and "Case assigned" in words(at)


def assign_button(at: AppTest) -> Any:
    return next(button for button in at.button if button.label == "Assign")


def test_resolve_with_a_new_time(world: World) -> None:
    world.cases = [case("k1", status="assigned", assigned_to="Asha")]
    at = open_page("cases")
    at.radio(key="action-k1").set_value(ReviewAction.RESCHEDULE).run()
    assert at.selectbox(key="slot-k1").options == ["16:00\u201318:00"]
    click(at, "resolve-send-k1")
    assert world.done == [("resolve", "k1", ReviewAction.RESCHEDULE, SLOTS[3], "Asha")]
    assert "Case resolved" in words(at)


def test_refusal_is_explained(world: World) -> None:
    world.cases = [case("k1", status="assigned", assigned_to="Asha")]
    world.refusal = ResultCode.SLOT_FULL
    at = click(open_page("cases"), "resolve-send-k1")
    assert "Nothing was changed" in words(at) and "That time was just taken" in words(at)


# --- Questions and logs --------------------------------------------------------------------------


def test_question_shows_sources_and_handoff(world: World) -> None:
    at = open_page("ask")
    assert "This page is not part of a customer&#x27;s call" in words(at)
    at.text_input(key="question").input("How much?")
    ask = next(button for button in at.button if button.label == "Ask")
    text = words(check(ask.click().run()))
    assert "Would go to a person" in text and ATTACK not in text
    # A distance of 0.2 is a match of 0.8, and 0.6 is below the limit. The limit itself counts.
    assert "The limit is 0.65." in text and "<b>0.65</b> Relevant" in text
    assert "<b>0.80</b> Relevant" in text and "<b>0.40</b> Below the limit" in text


def test_log_shows_steps_status_and_errors(world: World) -> None:
    world.view("old", finished=True)
    text = words(open_page("logs"))
    for expected in ("Input", "Output", "What changed", "Final status", "Search failed.", "Urgent"):
        assert expected in text


# --- Wording and the status check ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        (None, None),
        ({"appliance": None}, None),
        (
            {"appliance": "microwave", "problem": "no_heat", "preferred_slot": "after_lunch"},
            "Microwave, no heat, wants after lunch",
        ),
    ],
)
def test_details_text(details: dict[str, Any] | None, expected: str | None) -> None:
    assert shared.details_text(details) == expected


def test_times_are_indian() -> None:
    assert shared.show_moment(NOW.isoformat()) == "6 January, 10:00"
    assert shared.show_moment("not a time") == ""


def test_status_answers_at_once_and_refreshes_later(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status, "_cache", status._Cache())
    checks: list[int] = []

    def slow() -> HealthStatus:
        checks.append(1)
        time.sleep(0.2)
        return HealthStatus(False, DOWN)

    monkeypatch.setattr(postgres, "check_postgres", slow)
    monkeypatch.setattr(mongo, "check_mongo", lambda: HealthStatus(True, "ok"))
    assert status.get_status().postgres == HealthStatus(False, DOWN)
    assert status.get_status().is_out_of_date is False
    assert len(checks) == 1  # The second answer came from the cache.

    status._cache.checked_at -= status.FRESH_SECONDS + 1
    started = time.monotonic()
    status.get_status()
    assert time.monotonic() - started < 0.15  # The new check runs in the background.
    status.check_now()
    assert len(checks) >= 2
