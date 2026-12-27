"""Scheduling tool: carries out the Decision Agent's action in PostgreSQL.

The booking change, the decision and the documents are saved in one transaction. The customer is
told about it only if the change really happened.
"""

from typing import Any

from sqlalchemy import Connection

from app.db.postgres import transaction
from app.graph.messages import say, spoken_time
from app.graph.routing import DECISION_AGENT
from app.graph.saving import save_documents, save_outcome, visit_fields
from app.graph.state import CallState, Choice, Update, apply
from app.graph.steps import finish
from app.schemas import Decision, VisitStatus
from app.services import scheduling
from app.services.scheduling import AGREED, ScheduleResult

# The visit status that proves each action worked.
EXPECTED_STATUS: dict[str, tuple[VisitStatus, ...]] = {
    Choice.CONFIRM: AGREED,
    Choice.RESCHEDULE: AGREED,
    Choice.CANCEL: (VisitStatus.CANCELLED,),
    # A wanted place can become free in the same moment. It is then booked and confirmed.
    Choice.WAITING_LIST: (VisitStatus.WAITING_LIST, *AGREED),
}


def scheduling_tool(state: CallState) -> Update:
    action, visit_id = state["action"], state["visit_id"]
    if action is None or visit_id is None:
        raise RuntimeError("The scheduling tool needs an action and a visit.")

    with transaction() as db:
        result = run_action(db, visit_id, action)
        if not result.ok or result.status not in EXPECTED_STATUS[action["name"]]:
            return {
                "tool_result": {"code": result.code.value, "message": result.message},
                "next_node": DECISION_AGENT,
                **visit_fields(result),
            }
        update = {**visit_fields(result), **report_success(state, action, result)}
        final_state = apply(state, update)
        save_outcome(db, final_state)
        save_documents(db, final_state)
    return update


def run_action(db: Connection, visit_id: int, action: dict[str, Any]) -> ScheduleResult:
    name, slot = action["name"], action["slot"] or ""
    if name == Choice.CONFIRM:
        return scheduling.confirm_visit(visit_id, connection=db)
    if name == Choice.CANCEL:
        return scheduling.cancel_visit(visit_id, connection=db)
    if name == Choice.RESCHEDULE:
        return scheduling.reschedule_visit(visit_id, slot, connection=db)

    result = scheduling.add_to_waiting_list(visit_id, slot, connection=db)
    if result.ok and result.slot:
        # The wanted place was free after all, and the customer is on the phone to agree to it.
        return scheduling.confirm_visit(visit_id, connection=db)
    return result


def report_success(state: CallState, action: dict[str, Any], result: ScheduleResult) -> Update:
    language = state["customer_language"]
    if result.status == VisitStatus.CANCELLED:
        decision, text = Decision.CANCELLED, say("cancelled", language)
    elif result.status == VisitStatus.WAITING_LIST:
        wanted = spoken_time(action["slot"], language)
        decision, text = Decision.WAITING_LIST, say("waiting_list", language, wanted=wanted)
    else:
        decision = Decision.SCHEDULED
        text = say(
            "scheduled",
            language,
            slot=spoken_time(result.slot, language),
            technician=result.technician or "",
        )
    if action["name"] == Choice.CONFIRM:
        reason = f"The customer confirmed the visit for {result.slot} with {result.technician}."
    else:
        reason = f"{action['reason']} {result.message}"
    for place in result.filled:
        reason += f" {place.customer_name} got the free place at {place.slot}."
    return finish(state, decision, reason, text)
