"""Detail Agent: understands what the customer says and collects the repair details.

Every spoken reply is checked in this order: danger, do not call, low confidence, question,
cancel or change of mind, unclear time, missing details, clear.
"""

from typing import Any

from app.db.postgres import transaction
from app.graph import rules
from app.graph.messages import HINDI, say
from app.graph.routing import RAG_TOOL
from app.graph.saving import (
    record_choice,
    save_documents,
    save_outcome,
    save_response,
    visit_fields,
)
from app.graph.state import CallState, Update, agent_line, apply, last_question
from app.graph.steps import ask_again, continue_call, end_early, finish, hand_off
from app.schemas import Decision, InputType, Intent, Priority, RepairDetails
from app.services import extraction, handoffs, safety, scheduling


def detail_agent(state: CallState) -> Update:
    response = state["customer_response"]
    if response is None:
        return continue_call(state)  # The customer pressed 1 or 3, so ask for the details.
    if response["type"] == InputType.SPEECH:
        return handle_speech(state, response["value"])
    if response["type"] == InputType.DTMF:
        return handle_key(state, str(response["value"]).strip())
    save_response(state)
    return end_early(state)


def handle_key(state: CallState, key: str) -> Update:
    """Keys still work after the menu: 1 confirms, and 2 and 3 change the choice."""
    choice = rules.KEY_CHOICES.get(key)
    save_response(state, is_valid=choice is not None)
    if choice is None:
        sorry = agent_line(say("wrong_key", state["customer_language"]))
        update = ask_again(state)
        return {**update, "conversation_history": [sorry, *update.get("conversation_history", [])]}
    # A key names no time, so 3 always asks for one.
    details = state["repair_details"]
    details = {**details, "preferred_slot": None} if details else None
    return follow_choice(state, {}, choice.value, details)


def handle_speech(state: CallState, text: str) -> Update:
    language = HINDI if safety.is_hindi(text) else state["customer_language"]

    # Danger comes first and uses neither the LLM nor a database, so nothing can block it.
    if safety.is_danger(text):
        reason = f'Customer reported a possible danger: "{rules.shorten(text)}"'
        return report_danger(state, language, danger_details(language, reason), reason, text)

    save_response(state)
    if safety.is_do_not_call(text):
        return stop_calling(state, {"customer_language": language})

    turn = extraction.extract_turn(
        text,
        agent_question=last_question(state),
        offered_slots=state["offered_slots"],
        known_details=state["repair_details"],
        booked_slot=state["assigned_time_slot"],
        booked_appliance=state["appliance"],
    )
    if turn.details.language == HINDI:
        language = HINDI
    learned: Update = {
        "customer_language": language,
        "extracted_information": turn.model_dump(mode="json"),
        "repair_details": rules.merge_details(state["repair_details"], turn.details),
    }

    if turn.details.is_urgent:
        reason = turn.details.reason or "Customer reported a possible danger."
        danger = report_danger(state, language, turn.details, reason, text)
        return {**learned, **danger}
    if turn.intent is Intent.OPT_OUT:
        return stop_calling(state, learned)
    if problem := rules.cannot_be_trusted(turn):
        reason = f"{problem} {turn.details.reason or ''}".strip()
        next_action = "Read the transcript, then call the customer to find out what they need."
        return {**learned, **hand_off(reason, next_action)}

    # Work out what the customer wants now, and remember it even if a question comes first.
    earlier_slot = (state["repair_details"] or {}).get("preferred_slot")
    wanted = rules.wanted_slot(turn, state["offered_slots"])
    choice = rules.update_choice(
        state["choice"],
        turn,
        wanted=wanted,
        earlier_slot=earlier_slot,
        booked_slot=state["assigned_time_slot"],
        awaiting=state["awaiting"],
    )
    learned["unclear_reason"] = rules.why_unclear(turn, text, state["awaiting"])
    learned["repair_details"]["preferred_slot"] = rules.slot_after_reply(
        earlier_slot, wanted, state["choice"], choice
    )
    question = turn.customer_question or (text if turn.intent is Intent.ASK_QUESTION else None)
    return follow_choice(state, learned, choice, learned["repair_details"], question)


def follow_choice(
    state: CallState,
    learned: Update,
    choice: str | None,
    details: dict[str, Any] | None,
    question: str | None = None,
) -> Update:
    """Save the choice and the details together, then answer a question or continue."""
    visit_id = state["visit_id"]
    if visit_id is None:
        raise RuntimeError("A call without a visit must end before this step.")
    with transaction() as db:
        result = record_choice(db, state, choice)
        if (result is None or result.ok) and details:
            result = scheduling.save_repair_details(
                visit_id, RepairDetails.model_validate(details), connection=db
            )
            handoffs.save_extracted_details(
                db, state["call_id"], state["customer_id"], visit_id, details
            )

    changes: Update = {
        "unclear_reason": None,
        **learned,
        "choice": str(choice) if choice else None,
        "repair_details": details,
        **visit_fields(result),
    }
    if choice != state["choice"]:
        changes |= {"detail_questions": 0, "choice_asked": False}
    if result is not None and not result.ok:
        next_action = "Check the visit, then call the customer."
        refused = hand_off(f"The visit could not be updated: {result.message}", next_action)
        return {**changes, **refused}
    if question:
        return {**changes, "rag_query": question, "next_node": RAG_TOOL}
    return {**changes, **continue_call(apply(state, changes))}


def report_danger(
    state: CallState, language: str, details: RepairDetails, reason: str, text: str
) -> Update:
    """Give the safety message and hand the call to a person as urgent."""
    message = safety.SAFETY_MESSAGE_HINDI if language == HINDI else safety.SAFETY_MESSAGE
    return {
        "customer_language": language,
        "repair_details": rules.merge_details(state["repair_details"], details),
        "conversation_history": [agent_line(message)],
        **hand_off(
            reason,
            "Call the customer now about their safety. Decide about the visit after that.",
            priority=Priority.URGENT,
            opt_out=safety.is_do_not_call(text),
        ),
    }


def danger_details(language: str, reason: str) -> RepairDetails:
    """The details when the keyword check found the danger. Nothing else is known, so all empty."""
    return RepairDetails(
        appliance=None,
        problem=None,
        landmark=None,
        preferred_slot=None,
        language=language,
        is_clear=True,
        is_urgent=True,
        needs_human=True,
        reason=reason,
    )


def stop_calling(state: CallState, learned: Update) -> Update:
    """Block automated calls to this customer and end the call. The visit is not changed."""
    text = say("opted_out", learned["customer_language"])
    reason = "The customer asked not to be called again."
    update = {**learned, **finish(state, Decision.OPTED_OUT, reason, text)}
    final_state = apply(state, update)
    with transaction() as db:
        save_outcome(db, final_state)
        result = scheduling.mark_opted_out(state["customer_id"], connection=db)
        save_documents(db, final_state)
        if not result.ok:
            raise RuntimeError("The do-not-call flag was not saved.")  # Undoes the transaction.
    return update
