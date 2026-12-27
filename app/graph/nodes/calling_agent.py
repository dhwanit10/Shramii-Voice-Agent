"""Calling Agent: starts the call, reads the menu and handles the keys. It uses no LLM."""

from typing import Any

from app.db.postgres import transaction
from app.graph import rules
from app.graph.messages import say, spoken_time
from app.graph.routing import DECISION_AGENT, DETAIL_AGENT
from app.graph.saving import record_choice, save_response, visit_fields
from app.graph.state import CallState, CallStatus, Choice, Update
from app.graph.steps import ask, end_early, finish, hand_off
from app.schemas import Decision, InputType, VisitStatus
from app.services import queries


def calling_agent(state: CallState) -> Update:
    response = state["customer_response"]
    if response is None:
        return start_call(state)
    if response["type"] == InputType.SPEECH:
        return {"next_node": DETAIL_AGENT}  # Speech gets the same checks as every later reply.
    if response["type"] == InputType.DTMF:
        return handle_key(state, str(response["value"]).strip())
    save_response(state)
    return end_early(state)


def start_call(state: CallState) -> Update:
    """Load the visit, check whether the customer may be called, and read the menu."""
    customer = queries.get_customer_visit(state["customer_id"])
    if customer is None:
        raise LookupError("The customer was not found.")
    loaded = {
        "visit_id": customer["visit_id"],
        "appliance": customer["appliance"],
        "visit_status": customer["status"],
        "assigned_technician": customer["technician"],
        "assigned_time_slot": customer["slot"],
    }
    if customer["do_not_call"]:
        reason = "The customer asked for no more calls, so no call was made."
        return {
            **loaded,
            "call_status": CallStatus.NOT_CALLED.value,
            **finish(state, Decision.OPTED_OUT, reason),
        }
    if nothing_to_confirm := explain_closed_visit(state, customer):
        return {**loaded, **nothing_to_confirm}
    return {**loaded, **ask(state, say("greeting", state["customer_language"]), "menu")}


def explain_closed_visit(state: CallState, customer: dict[str, Any]) -> Update | None:
    """End the call if there is no open visit to confirm. Nothing is changed."""
    language, status = state["customer_language"], customer["status"]
    if status == VisitStatus.CANCELLED:
        reason = "The visit was already cancelled, so there was nothing to confirm."
        return finish(state, Decision.CANCELLED, reason, say("already_cancelled", language))
    if status == VisitStatus.UNDER_REVIEW:
        reason = "The visit is already waiting for a person to decide."
        text = say("already_under_review", language)
        return {"needs_human": True, **finish(state, Decision.HUMAN_HANDOFF, reason, text)}
    if status is None and customer["waiting_for"] is None:
        return hand_off(
            "The customer has no visit to confirm.",
            "Check whether the customer needs a visit, then call them.",
        )
    if status in (None, VisitStatus.WAITING_LIST):
        wanted = customer["waiting_for"]
        reason = "The customer is still on the waiting list, so there was no visit to confirm."
        text = say("already_waiting", language, wanted=spoken_time(wanted, language))
        return finish(state, Decision.WAITING_LIST, reason, text)
    return None


def handle_key(state: CallState, key: str) -> Update:
    choice = rules.KEY_CHOICES.get(key)
    save_response(state, is_valid=choice is not None)
    if choice is None:
        return handle_wrong_key(state)
    if choice is Choice.CANCEL:
        return {"choice": choice.value, "next_node": DECISION_AGENT}

    with transaction() as db:
        result = record_choice(db, state, choice)
    if result is None or not result.ok:
        message = result.message if result else "There is no visit to change."
        return hand_off(
            f"The visit could not be updated: {message}",
            "Check the visit, then call the customer.",
        )
    return {
        "choice": choice.value,
        "customer_response": None,  # Handled here, so the Detail Agent asks its first question.
        "next_node": DETAIL_AGENT,
        **visit_fields(result),
    }


def handle_wrong_key(state: CallState) -> Update:
    """Two wrong keys repeat the menu, and the third ends the call."""
    language = state["customer_language"]
    wrong_keys = state["wrong_keys"] + 1
    if wrong_keys >= rules.MAX_WRONG_KEYS:
        reason = f"The customer pressed a wrong key {wrong_keys} times."
        text = say("wrong_key_goodbye", language)
        return {"wrong_keys": wrong_keys, **finish(state, Decision.INVALID_INPUT, reason, text)}
    return {"wrong_keys": wrong_keys, **ask(state, say("wrong_key", language), "menu")}
