"""Phase 2: handoff cases, their sync state and the call documents sent to MongoDB."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from pymongo.errors import ServerSelectionTimeoutError
from sqlalchemy import text

from app.db import mongo, outbox, postgres
from app.db.common import DatabaseUnavailableError
from app.db.mongo import MongoCollection
from app.schemas import (
    Decision,
    DecisionResult,
    HandoffCase,
    HandoffStatus,
    Priority,
    Slot,
)
from app.services import handoffs, queries, scheduling
from app.services.scheduling import ResultCode, ReviewAction

START = datetime(2026, 1, 1, 10, tzinfo=UTC)


@pytest.fixture(autouse=True)
def database(fresh_db: None) -> None:
    """Every test here starts with the demo data in both databases."""


@pytest.fixture
def mongo_down(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make every MongoDB read and write fail, as if the server were unreachable."""

    def fail_to_write(*_: object) -> None:
        raise ServerSelectionTimeoutError("simulated")

    def fail_to_read(*_: object) -> None:
        raise DatabaseUnavailableError("simulated")

    with monkeypatch.context() as patch:
        patch.setattr(mongo, "upsert_document", fail_to_write)
        patch.setattr(mongo, "find_human_cases", fail_to_read)
        yield


def add_case(
    call_id: str,
    customer_id: str = "C104",
    priority: Priority = Priority.NORMAL,
    minutes: int = 0,
    with_visit: bool = True,
) -> int | None:
    """Hold the customer's visit and save a case for it, as the call graph will do."""
    with postgres.transaction() as connection:
        row = queries.get_customer_visit(customer_id, connection=connection)
        assert row is not None
        visit_id = row["visit_id"] if with_visit else None
        if visit_id is not None:
            scheduling.hold_for_review(visit_id, connection=connection)
        handoffs.create_handoff(
            connection,
            HandoffCase(
                call_id=call_id,
                customer_id=customer_id,
                customer_name=row["customer"],
                visit_id=visit_id,
                priority=priority,
                reason="Customer reported a burning smell.",
                next_action="Call the customer now.",
                created_at=START + timedelta(minutes=minutes),
            ),
        )
    return visit_id


def visit(customer_id: str) -> tuple[str, str | None, bool]:
    row = queries.get_customer_visit(customer_id)
    assert row is not None
    return row["status"], row["slot"], row["needs_human"]


def listed(status: HandoffStatus | None = None) -> list[tuple[str, str, bool]]:
    return [
        (case["call_id"], case["status"], case["sync_pending"])
        for case in handoffs.list_handoffs(status)
    ]


def test_list_is_urgent_first_then_newest() -> None:
    add_case("old", minutes=0)
    add_case("urgent-old", "C101", Priority.URGENT, minutes=1)
    outbox.deliver_pending()
    add_case("new", "C105", minutes=2)
    add_case("urgent-new", "C106", Priority.URGENT, minutes=3)
    assert listed() == [
        ("urgent-new", "pending", True),
        ("urgent-old", "pending", False),
        ("new", "pending", True),
        ("old", "pending", False),
    ]
    assert queries.dashboard_metrics()["human_cases"] == 4


def test_an_undelivered_change_replaces_the_copy_in_mongodb() -> None:
    add_case("call-1")
    outbox.deliver_pending()
    assert handoffs.assign_handoff("call-1", "Asha").ok
    assert listed() == [("call-1", "assigned", True)]
    assert listed(HandoffStatus.PENDING) == []  # MongoDB still says pending.
    outbox.deliver_pending()
    assert listed(HandoffStatus.ASSIGNED) == [("call-1", "assigned", False)]
    [saved] = mongo.find_human_cases()
    assert saved["assigned_to"] == "Asha"
    assert isinstance(saved["assigned_at"], datetime)


def test_urgent_case_is_listed_while_mongodb_is_down(mongo_down: None) -> None:
    add_case("normal", "C101", minutes=5)
    add_case("urgent", priority=Priority.URGENT)
    assert outbox.deliver_pending().delivered == 0
    assert listed() == [("urgent", "pending", True), ("normal", "pending", True)]
    assert listed(HandoffStatus.RESOLVED) == []


def test_delivered_cases_are_still_listed_while_mongodb_is_down(
    request: pytest.FixtureRequest,
) -> None:
    add_case("delivered")
    outbox.deliver_pending()
    request.getfixturevalue("mongo_down")
    add_case("waiting", "C101", Priority.URGENT)
    assert listed() == [("waiting", "pending", True), ("delivered", "pending", False)]
    assert handoffs.resolve_handoff("delivered", ReviewAction.CONFIRM).ok
    assert listed(HandoffStatus.RESOLVED) == [("delivered", "resolved", True)]


def test_saving_a_case_again_keeps_the_work_done_on_it() -> None:
    add_case("call-1", priority=Priority.URGENT)
    handoffs.assign_handoff("call-1", "Asha")
    add_case("call-1", priority=Priority.NORMAL, minutes=30)
    [case] = handoffs.list_handoffs()
    assert (case["status"], case["priority"]) == ("assigned", "urgent")
    assert case["created_at"] == START


def test_assign_refusals_and_repeats() -> None:
    assert handoffs.assign_handoff("missing", "Asha").code == ResultCode.NOT_FOUND
    add_case("call-1")
    assert handoffs.assign_handoff("call-1", "Asha").code == ResultCode.DONE
    assert handoffs.assign_handoff("call-1", "Asha").code == ResultCode.UNCHANGED
    assert handoffs.assign_handoff("call-1", "Vivek").code == ResultCode.DONE
    handoffs.resolve_handoff("call-1", ReviewAction.CONFIRM)
    assert handoffs.assign_handoff("call-1", "Asha").code == ResultCode.ALREADY_RESOLVED


@pytest.mark.parametrize(
    ("action", "slot", "expected"),
    [
        (ReviewAction.CONFIRM, None, ("confirmed", "11:00-13:00", False)),
        (ReviewAction.CANCEL, None, ("cancelled", None, False)),
        (ReviewAction.RESCHEDULE, Slot.SLOT_14, ("rescheduled", "14:00-16:00", False)),
    ],
)
def test_resolving_updates_the_visit_and_the_case(
    action: ReviewAction, slot: str | None, expected: tuple[str, str | None, bool]
) -> None:
    add_case("call-1")
    result = handoffs.resolve_handoff("call-1", action, slot, resolved_by="Asha")
    assert result.ok
    assert result.schedule is not None and result.schedule.slot == expected[1]
    assert visit("C104") == expected
    outbox.deliver_pending()
    [case] = handoffs.list_handoffs(HandoffStatus.RESOLVED)
    assert (case["resolution"], case["resolved_by"]) == (action.value, "Asha")
    assert queries.dashboard_metrics()["human_cases"] == 0

    assert handoffs.resolve_handoff("call-1", action, slot).code == ResultCode.UNCHANGED
    other = ReviewAction.CANCEL if action != ReviewAction.CANCEL else ReviewAction.CONFIRM
    assert handoffs.resolve_handoff("call-1", other).code == ResultCode.ALREADY_RESOLVED
    assert visit("C104") == expected


def test_a_refused_change_leaves_the_case_open() -> None:
    add_case("call-1")
    result = handoffs.resolve_handoff("call-1", ReviewAction.RESCHEDULE, Slot.SLOT_09)
    assert (result.ok, result.code) == (False, ResultCode.SLOT_FULL)
    assert listed() == [("call-1", "pending", True)]
    assert visit("C104") == ("under_review", "11:00-13:00", True)


def test_visit_and_case_are_saved_together_or_not_at_all(monkeypatch: pytest.MonkeyPatch) -> None:
    add_case("call-1")

    def fail(*_: object) -> None:
        raise RuntimeError("saving the case failed")

    with monkeypatch.context() as patch:
        patch.setattr(outbox, "save_document", fail)
        with pytest.raises(RuntimeError):
            handoffs.resolve_handoff("call-1", ReviewAction.CANCEL)
    assert visit("C104") == ("under_review", "11:00-13:00", True)
    assert listed() == [("call-1", "pending", True)]


def test_a_case_without_a_visit_can_be_closed() -> None:
    assert handoffs.resolve_handoff("missing", ReviewAction.CONFIRM).code == ResultCode.NOT_FOUND
    add_case("call-1", "C114", with_visit=False)
    result = handoffs.resolve_handoff("call-1", ReviewAction.CONFIRM)
    assert (result.ok, result.schedule) == (True, None)
    assert listed(HandoffStatus.RESOLVED) == [("call-1", "resolved", True)]


def test_call_documents_are_saved_for_mongodb() -> None:
    transcript = [{"speaker": "customer", "text": "फ्रिज ठंडा नहीं कर रहा"}]
    details = {"appliance": "refrigerator", "problem": "cooling_issue"}
    logs = [{"node": "decision_agent", "at": datetime.now(UTC)}]
    case = HandoffCase(
        call_id="call-1",
        customer_id="C101",
        customer_name="Aarav Mehta",
        visit_id=1,
        reason="The price is unknown.",
        next_action="Tell the customer the price.",
    )
    decision = DecisionResult(
        customer_id="C101", decision=Decision.HUMAN_HANDOFF, reason="The price is unknown."
    )
    with postgres.transaction() as connection:
        handoffs.save_transcript(connection, "call-1", "C101", 1, transcript)
        handoffs.save_extracted_details(connection, "call-1", "C101", 1, details)
        handoffs.save_decision_log(
            connection,
            "call-1",
            1,
            decision,
            transcript=transcript,
            extracted_details=details,
            execution_logs=logs,
            handoff=case,
        )
        assert connection.scalar(text("SELECT count(*) FROM mongo_outbox")) == 3
    assert outbox.deliver_pending().delivered == 3

    saved = mongo.get_document(MongoCollection.CALL_TRANSCRIPTS, "call-1")
    assert saved is not None and saved["transcript"] == transcript
    saved = mongo.get_document(MongoCollection.EXTRACTED_DETAILS, "call-1")
    assert saved is not None and saved["extracted_details"] == details
    saved = mongo.get_document(MongoCollection.AGENT_DECISION_LOGS, "call-1")
    assert saved is not None
    assert (saved["customer_id"], saved["visit_id"], saved["decision"]) == (
        "C101",
        1,
        "human_handoff",
    )
    assert saved["transcript"] == transcript
    assert saved["extracted_details"] == details
    assert saved["handoff"]["next_action"] == "Tell the customer the price."
    assert saved["execution_logs"][0]["node"] == "decision_agent"
