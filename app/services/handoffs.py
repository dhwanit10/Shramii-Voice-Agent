"""Handoff cases for people, and the call documents saved in MongoDB.

Every document goes through the outbox: it is saved in PostgreSQL first and sent to MongoDB later.
After the transaction is committed, call outbox.deliver_pending() to send it.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, text

from app.config import ConfigError
from app.db import mongo, outbox
from app.db.common import DatabaseUnavailableError
from app.db.mongo import Document, MongoCollection
from app.schemas import DecisionResult, HandoffCase, HandoffStatus, Priority
from app.services.scheduling import (
    ResultCode,
    ReviewAction,
    ScheduleResult,
    lock_visit,
    resolve_review,
    use_transaction,
)

CASES = MongoCollection.HUMAN_HANDOFF_CASES


@dataclass(frozen=True)
class HandoffResult:
    """What happened to a case. `schedule` shows the visit change, if there was one."""

    ok: bool
    code: ResultCode
    message: str
    call_id: str
    schedule: ScheduleResult | None = None


# --- Handoff cases ---


def create_handoff(connection: Connection, case: HandoffCase) -> None:
    """Save a case in the caller's transaction.

    Saving the same call again updates the text, but keeps the work a person already did on it
    and never makes an urgent case normal.
    """
    document = case.model_dump()
    saved = _lock_case(connection, case.call_id)
    if saved:
        del document["status"], document["created_at"]
        if saved["priority"] == Priority.URGENT:
            document["priority"] = Priority.URGENT
    outbox.save_document(connection, CASES, case.call_id, document)


def list_handoffs(status: HandoffStatus | None = None) -> list[Document]:
    """Return the cases, urgent first and then newest first.

    A case not yet in MongoDB is newer than MongoDB's copy, so it replaces it and has
    sync_pending=True. If MongoDB is down, all cases are read from PostgreSQL instead.
    """
    # PostgreSQL is read first. A case delivered in between is then seen twice, never missed.
    with use_transaction(None) as db:
        rows = db.execute(
            text("""
                SELECT call_id, document, delivered_at IS NULL AS sync_pending
                FROM mongo_outbox WHERE collection = :collection
            """),
            {"collection": CASES.value},
        ).all()
    from_outbox = {
        row.call_id: {**_with_dates(row.document), "sync_pending": row.sync_pending} for row in rows
    }
    try:
        cases = {
            case["call_id"]: {**case, "sync_pending": False} for case in mongo.find_human_cases()
        }
        pending = {key: case for key, case in from_outbox.items() if case["sync_pending"]}
        cases.update(pending)
    except (ConfigError, DatabaseUnavailableError):
        cases = from_outbox

    # The status is checked after merging, because MongoDB's copy can have an old status.
    wanted = [case for case in cases.values() if status is None or case["status"] == status]
    wanted.sort(key=lambda case: case["created_at"], reverse=True)
    return sorted(wanted, key=lambda case: case["priority"] != Priority.URGENT)


def assign_handoff(
    call_id: str, assigned_to: str, *, connection: Connection | None = None
) -> HandoffResult:
    """Give an open case to a person. It can be given to someone else later."""
    with use_transaction(connection) as db:
        case = _lock_case(db, call_id)
        if case is None:
            return _case_not_found(call_id)
        if case["status"] == HandoffStatus.RESOLVED:
            return _already_resolved(call_id)
        if case.get("assigned_to") == assigned_to:
            message = f"The case was already assigned to {assigned_to}."
            return HandoffResult(True, ResultCode.UNCHANGED, message, call_id)
        changes = {
            "status": HandoffStatus.ASSIGNED,
            "assigned_to": assigned_to,
            "assigned_at": datetime.now(UTC),
        }
        outbox.save_document(db, CASES, call_id, changes)
        return HandoffResult(True, ResultCode.DONE, f"Assigned to {assigned_to}.", call_id)


def resolve_handoff(
    call_id: str,
    action: ReviewAction,
    slot: str | None = None,
    *,
    resolved_by: str | None = None,
    connection: Connection | None = None,
) -> HandoffResult:
    """Apply a person's choice to the visit and close the case, both or neither.

    A case without a visit is only closed.
    """
    with use_transaction(connection) as db:
        # Lock the visit before the case, in the same order as the call graph.
        visit_id = db.scalar(
            text("""
                SELECT CAST(document ->> 'visit_id' AS integer) FROM mongo_outbox
                WHERE collection = :collection AND call_id = :call_id
            """),
            {"collection": CASES.value, "call_id": call_id},
        )
        if visit_id is not None:
            lock_visit(db, visit_id)
        case = _lock_case(db, call_id)
        if case is None:
            return _case_not_found(call_id)
        if case["status"] == HandoffStatus.RESOLVED:
            if (case["resolution"], case["resolution_slot"]) == (action, slot):
                message = "The case was already resolved this way."
                return HandoffResult(True, ResultCode.UNCHANGED, message, call_id)
            return _already_resolved(call_id)

        schedule = None
        if visit_id is not None:
            schedule = resolve_review(visit_id, action, slot, connection=db)
            if not schedule.ok:
                return HandoffResult(False, schedule.code, schedule.message, call_id, schedule)
        changes = {
            "status": HandoffStatus.RESOLVED,
            "resolution": action,
            "resolution_slot": slot,
            "resolved_by": resolved_by,
            "resolved_at": datetime.now(UTC),
        }
        outbox.save_document(db, CASES, call_id, changes)
        message = schedule.message if schedule else "The case was closed. It had no visit."
        return HandoffResult(True, ResultCode.DONE, message, call_id, schedule)


def _lock_case(db: Connection, call_id: str) -> Document | None:
    """Lock and return a case. The outbox keeps every case, including delivered ones."""
    return db.scalar(
        text("""
            SELECT document FROM mongo_outbox
            WHERE collection = :collection AND call_id = :call_id FOR UPDATE
        """),
        {"collection": CASES.value, "call_id": call_id},
    )


def _with_dates(document: Document) -> Document:
    """Turn the outbox's date texts into dates, as MongoDB returns them."""
    return {
        key: datetime.fromisoformat(value)
        if key.endswith("_at") and isinstance(value, str)
        else value
        for key, value in document.items()
    }


def _case_not_found(call_id: str) -> HandoffResult:
    return HandoffResult(False, ResultCode.NOT_FOUND, "The case was not found.", call_id)


def _already_resolved(call_id: str) -> HandoffResult:
    message = "The case was already resolved."
    return HandoffResult(False, ResultCode.ALREADY_RESOLVED, message, call_id)


# --- Call documents ---


def save_transcript(
    connection: Connection,
    call_id: str,
    customer_id: str,
    visit_id: int | None,
    transcript: list[dict[str, Any]],
) -> None:
    """Save the whole conversation so far. Each item has the TranscriptLine fields."""
    document = {"customer_id": customer_id, "visit_id": visit_id, "transcript": transcript}
    outbox.save_document(connection, MongoCollection.CALL_TRANSCRIPTS, call_id, document)


def save_extracted_details(
    connection: Connection,
    call_id: str,
    customer_id: str,
    visit_id: int | None,
    details: dict[str, Any],
) -> None:
    """Save the extracted JSON, which has the RepairDetails fields."""
    document = {"customer_id": customer_id, "visit_id": visit_id, "extracted_details": details}
    outbox.save_document(connection, MongoCollection.EXTRACTED_DETAILS, call_id, document)


def save_decision_log(
    connection: Connection,
    call_id: str,
    visit_id: int | None,
    decision: DecisionResult,
    *,
    transcript: list[dict[str, Any]],
    extracted_details: dict[str, Any] | None,
    execution_logs: list[dict[str, Any]],
    handoff: HandoffCase | None = None,
    call_status: str | None = None,
) -> None:
    """Save the complete record of one call: what was said, understood, decided and done."""
    document = {
        **decision.model_dump(),
        "visit_id": visit_id,
        "call_status": call_status,
        "transcript": transcript,
        "extracted_details": extracted_details,
        # The case status is left out, because it changes later in human_handoff_cases.
        "handoff": handoff.model_dump(include={"priority", "reason", "next_action", "created_at"})
        if handoff
        else None,
        "execution_logs": execution_logs,
    }
    outbox.save_document(connection, MongoCollection.AGENT_DECISION_LOGS, call_id, document)


def get_call_log(call_id: str) -> Document | None:
    """Return the saved decision log. If MongoDB is behind or down, read it from PostgreSQL."""
    with use_transaction(None) as db:
        row = db.execute(
            text("""
                SELECT document, delivered_at IS NULL AS sync_pending FROM mongo_outbox
                WHERE collection = :collection AND call_id = :call_id
            """),
            {"collection": MongoCollection.AGENT_DECISION_LOGS.value, "call_id": call_id},
        ).one_or_none()
    if row is None:
        return None
    if not row.sync_pending:
        try:
            saved = mongo.get_document(MongoCollection.AGENT_DECISION_LOGS, call_id)
        except (ConfigError, DatabaseUnavailableError):
            saved = None
        if saved is not None:
            return saved
    return {"call_id": call_id, **_with_dates(row.document)}
