"""Decision Agent: decides what happens to the visit. It uses fixed rules and no LLM.

It gives the scheduling tool one action with a one-line reason. If the tool refuses, it offers
other times or hands the call to a person.
"""

from typing import Any

from app.graph import rules
from app.graph.messages import join_words, say, spoken_time
from app.graph.routing import SCHEDULING_TOOL
from app.graph.state import CallState, Choice, Update
from app.graph.steps import ask, hand_off
from app.schemas import Priority
from app.services import queries, scheduling
from app.services.scheduling import ResultCode, slots_for

CHECK_AND_CALL = "Check the visit, then call the customer to agree what to do."


def decision_agent(state: CallState) -> Update:
    refusal = state["tool_result"]
    if refusal is None:
        return choose_action(state)
    if refusal["code"] == ResultCode.SLOT_FULL:
        return offer_other_slots(state)
    if refusal["code"] == ResultCode.PLACE_AVAILABLE:
        # A place became free while the customer was choosing the waiting list, so book it.
        return act(state, Choice.RESCHEDULE, "A place became free at the time they wanted.")
    return {
        "tool_result": None,
        **hand_off(f"The booking could not be changed: {refusal['message']}", CHECK_AND_CALL),
    }


def choose_action(state: CallState) -> Update:
    """Turn the customer's choice into one action. Urgent and unclear cases never get one."""
    choice = state["choice"]
    details: dict[str, Any] = state["repair_details"] or {}
    slot = details.get("preferred_slot")

    if details.get("is_urgent"):
        return hand_off("The customer reported a danger.", CHECK_AND_CALL, priority=Priority.URGENT)
    if choice == Choice.CANCEL:
        return act(state, Choice.CANCEL, "The customer asked to cancel.")
    if choice == Choice.CONFIRM:
        return act(state, Choice.CONFIRM, "The customer confirmed and gave the repair details.")
    if choice == Choice.RESCHEDULE and slots_for(slot):
        return act(state, Choice.RESCHEDULE, f"The customer asked for {in_words(slot)}.")
    if choice == Choice.WAITING_LIST and slots_for(slot):
        reason = f"The customer declined the other times and waits for {in_words(slot)}."
        return act(state, Choice.WAITING_LIST, reason)
    return hand_off("It is not clear what the customer wants.", CHECK_AND_CALL)


def act(state: CallState, name: Choice, reason: str) -> Update:
    slot = (state["repair_details"] or {}).get("preferred_slot")
    return {
        "action": {"name": name.value, "slot": slot, "reason": reason},
        "tool_result": None,
        "next_node": SCHEDULING_TOOL,
    }


def offer_other_slots(state: CallState) -> Update:
    """Offer up to two free times, keeping the current visit, or the waiting list."""
    customer = queries.get_customer_visit(state["customer_id"])
    if customer is None or customer["service_date"] is None:
        raise LookupError("The visit was not found.")
    wanted = (state["repair_details"] or {}).get("preferred_slot")
    not_useful = [*slots_for(wanted), customer["slot"]]
    offered = [
        slot.value
        for slot in scheduling.free_slots(customer["service_date"])
        if slot not in not_useful
    ][: rules.MAX_OFFERED_SLOTS]

    language = state["customer_language"]
    text = say(
        "offer" if offered else "nothing_free",
        language,
        wanted=spoken_time(wanted, language),
        slots=join_words([spoken_time(slot, language) for slot in offered], language, "or"),
        current=spoken_time(customer["slot"], language),
    )
    return {"tool_result": None, **ask(state, text, "offer", offered)}


def in_words(slot: str | None) -> str:
    return spoken_time(slot, "English")
