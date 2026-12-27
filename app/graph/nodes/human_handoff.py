"""Human handoff: creates a case for a person and keeps the customer's booked place.

It never says that a person has already looked at the case.
"""

from sqlalchemy import Connection

from app.db.postgres import transaction
from app.graph.messages import say, spoken_time
from app.graph.saving import add_response, save_documents, save_outcome, visit_fields
from app.graph.state import CallState, CallStatus, Choice, Update, agent_line, apply
from app.schemas import Decision, DecisionResult, HandoffCase, Priority
from app.services import handoffs, queries, scheduling
from app.services.scheduling import AGREED, ScheduleResult

ALSO_WANTED: dict[str | None, str] = {
    Choice.CANCEL: " They also asked to cancel the visit.",
    Choice.RESCHEDULE: " They also asked for another time.",
}


def human_handoff(state: CallState) -> Update:
    with transaction() as db:
        return save_case(db, state)


def save_case(db: Connection, state: CallState) -> Update:
    """Hold the visit and save the case with all documents, in the caller's transaction."""
    request = state["handoff"]
    customer = queries.get_customer_visit(state["customer_id"], connection=db)
    if request is None or customer is None:
        raise RuntimeError("A handoff needs a request and a customer.")
    visit_id: int | None = customer["visit_id"]

    # The visit is changed first and the documents are saved last, as scheduling.py explains.
    held = None
    if visit_id is not None:
        stays_confirmed = (
            request["keep_confirmed"]
            and state["choice"] == Choice.CONFIRM
            and customer["status"] in AGREED
        )
        held = hold_visit(db, visit_id, stays_confirmed)
    if request["opt_out"]:
        scheduling.mark_opted_out(state["customer_id"], connection=db)
    # Saved here too, in case the node that asked for help failed before it could save it.
    add_response(db, state)

    slot = held.slot if held else None
    update: Update = {
        "visit_id": visit_id,
        **visit_fields(held),
        "needs_human": True,
        "human_handoff_reason": request["reason"],
        "decision": DecisionResult(
            customer_id=state["customer_id"],
            decision=Decision.HUMAN_HANDOFF,
            priority=Priority(request["priority"]),
            reason=request["reason"],
        ).model_dump(mode="json"),
        "conversation_history": closing_words(state, slot),
    }
    details = state["repair_details"] or {}
    urgent = request["priority"] == Priority.URGENT
    case = HandoffCase(
        call_id=state["call_id"],
        customer_id=state["customer_id"],
        customer_name=customer["customer"],
        visit_id=visit_id,
        appliance=details.get("appliance") or customer["appliance"],
        problem=details.get("problem")
        or customer["problem"]
        or ("safety_hazard" if urgent else None),
        priority=Priority(request["priority"]),
        reason=request["reason"],
        transcript=apply(state, update)["conversation_history"],
        next_action=request["next_action"] + ALSO_WANTED.get(state["choice"], ""),
    )
    update["handoff_case"] = case.model_dump(mode="json")

    final_state = apply(state, update)
    save_outcome(db, final_state)
    handoffs.create_handoff(db, case)
    save_documents(db, final_state)
    return update


def hold_visit(db: Connection, visit_id: int, stays_confirmed: bool) -> ScheduleResult:
    """Keep the place. A confirmed visit that only needs extra help stays confirmed."""
    if not stays_confirmed:
        result = scheduling.hold_for_review(visit_id, connection=db)
        if result.ok:
            return result
        # Someone cancelled the visit in the meantime. A person must still see the case.
    result = scheduling.flag_for_human(visit_id, connection=db)
    if not result.ok:
        raise RuntimeError("The visit could not be marked for a person.")
    return result


def closing_words(state: CallState, slot: str | None) -> list[dict[str, str | None]]:
    """Say goodbye, unless the customer has gone or was just given the safety message."""
    urgent = state["handoff"] is not None and state["handoff"]["priority"] == Priority.URGENT
    if urgent or state["call_status"] != CallStatus.IN_PROGRESS:
        return []
    language = state["customer_language"]
    if slot is None:
        return [agent_line(say("handoff_no_place", language))]
    return [agent_line(say("handoff", language, slot=spoken_time(slot, language)))]
