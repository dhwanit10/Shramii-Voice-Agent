"""How the nodes save a call. Everything here joins the caller's transaction or opens its own.

Saving twice is safe: replies are identified by call and turn, and documents by call.
"""

from sqlalchemy import Connection

from app.db.postgres import transaction
from app.graph.state import CallState, Choice, Update
from app.schemas import CustomerInput, Decision, DecisionResult, HandoffCase
from app.services import handoffs, scheduling
from app.services.scheduling import ScheduleResult


def save_response(state: CallState, *, is_valid: bool = True) -> None:
    """Save the customer's latest reply and the transcript at once, before acting on them."""
    with transaction() as db:
        add_response(db, state, is_valid=is_valid)
        handoffs.save_transcript(
            db,
            state["call_id"],
            state["customer_id"],
            state["visit_id"],
            state["conversation_history"],
        )


def add_response(db: Connection, state: CallState, *, is_valid: bool = True) -> None:
    if state["customer_response"] is None:
        return
    scheduling.record_call_response(
        state["call_id"],
        state["turn"],
        state["customer_id"],
        CustomerInput.model_validate(state["customer_response"]),
        visit_id=state["visit_id"],
        is_valid=is_valid,
        connection=db,
    )


def record_choice(db: Connection, state: CallState, choice: str | None) -> ScheduleResult | None:
    """Update the visit to match the customer's choice. The booked place is always kept.

    Cancelling and moving are done later by the scheduling tool. Returns None if nothing is due.
    """
    visit_id = state["visit_id"]
    if visit_id is None:
        return None
    if choice == Choice.CONFIRM:
        return scheduling.confirm_visit(visit_id, connection=db)
    if choice == Choice.RESCHEDULE:
        return scheduling.request_reschedule(visit_id, connection=db)
    if choice == Choice.UNDECIDED:
        return scheduling.withdraw_confirmation(visit_id, connection=db)
    return None


def visit_fields(result: ScheduleResult | None) -> Update:
    """The state fields that show the visit after a scheduling operation."""
    if result is None or result.status is None:
        return {}
    return {
        "visit_status": result.status,
        "assigned_technician": result.technician,
        "assigned_time_slot": result.slot,
    }


def save_outcome(db: Connection, state: CallState) -> None:
    """Show the decision of this call on the visit. Call this before save_documents."""
    if state["visit_id"] is not None and state["decision"]:
        outcome = Decision(state["decision"]["decision"])
        scheduling.set_last_call_outcome(state["visit_id"], outcome, connection=db)


def save_documents(db: Connection, state: CallState) -> None:
    """Queue the documents of this call for MongoDB."""
    call_id, customer_id, visit_id = state["call_id"], state["customer_id"], state["visit_id"]
    transcript, details = state["conversation_history"], state["repair_details"]
    if transcript:
        handoffs.save_transcript(db, call_id, customer_id, visit_id, transcript)
    if details:
        handoffs.save_extracted_details(db, call_id, customer_id, visit_id, details)
    if state["decision"]:
        case = state["handoff_case"]
        handoffs.save_decision_log(
            db,
            call_id,
            visit_id,
            DecisionResult.model_validate(state["decision"]),
            transcript=transcript,
            extracted_details=details,
            execution_logs=state["execution_logs"],
            handoff=HandoffCase.model_validate(case) if case else None,
            call_status=state["call_status"],
        )
