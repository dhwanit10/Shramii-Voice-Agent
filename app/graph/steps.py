"""The steps shared by several nodes: ask the customer, hand the call to a person, or end it.

Each function returns a state update with `next_node`. None of them uses the LLM or a database.
"""

from app.graph import rules
from app.graph.messages import ask_for_details, join_words, say, spoken_time
from app.graph.routing import DECISION_AGENT, HUMAN_HANDOFF, PERSISTENCE, WAIT_FOR_CUSTOMER
from app.graph.state import CallState, CallStatus, Choice, Update, agent_line, last_question
from app.schemas import Decision, DecisionResult, InputType, Priority

FIELD_NAMES = {"problem": "the problem", "landmark": "a landmark", "preferred_slot": "a time"}


def ask(
    state: CallState, question: str, awaiting: str, offered_slots: list[str] | None = None
) -> Update:
    """Ask the customer something and wait. After too many replies, a person takes over instead."""
    if state["turn"] >= rules.MAX_TURNS:
        return hand_off(
            f"The call reached {rules.MAX_TURNS} replies without a result.",
            "Read the transcript, then call the customer to finish the booking.",
            keep_confirmed=True,
        )
    return {
        "next_node": WAIT_FOR_CUSTOMER,
        "awaiting": awaiting,
        "offered_slots": offered_slots or [],
        "conversation_history": [agent_line(question)],
    }


def ask_again(state: CallState) -> Update:
    """Repeat the last question without changing anything."""
    return ask(state, last_question(state), state["awaiting"] or "menu", state["offered_slots"])


def hand_off(
    reason: str,
    next_action: str,
    *,
    priority: Priority = Priority.NORMAL,
    keep_confirmed: bool = False,
    opt_out: bool = False,
) -> Update:
    """Ask the human_handoff node to create a case for a person.

    `keep_confirmed`: a confirmed visit stays confirmed, because only extra help is needed.
    `opt_out`: the customer also asked for no more calls.
    """
    return {
        "next_node": HUMAN_HANDOFF,
        "handoff": {
            "reason": reason,
            "next_action": next_action,
            "priority": priority.value,
            "keep_confirmed": keep_confirmed,
            "opt_out": opt_out,
        },
    }


def finish(state: CallState, decision: Decision, reason: str, text: str | None = None) -> Update:
    """End the call with a decision that needs no further work."""
    result = DecisionResult(customer_id=state["customer_id"], decision=decision, reason=reason)
    return {
        "next_node": PERSISTENCE,
        "decision": result.model_dump(mode="json"),
        "conversation_history": [agent_line(text)] if text else [],
    }


def continue_call(state: CallState, *, after_answer: bool = False) -> Update:
    """Decide what comes next from everything the customer has said so far.

    `after_answer`: the customer had a question, so the open question is repeated. This does not
    count as asking twice.
    """
    language = state["customer_language"]
    choice = state["choice"]
    missing = rules.missing_details(choice, state["repair_details"])
    step = rules.next_step(choice, state["unclear_reason"], missing)

    if step is rules.NextStep.DECIDE:
        return {"next_node": DECISION_AGENT}

    if step is rules.NextStep.HAND_OFF_UNCLEAR:
        return hand_off(
            state["unclear_reason"] or "The customer's reply was not clear.",
            "Call the customer and agree on an exact time.",
        )

    if step is rules.NextStep.ASK_MENU:
        return ask(state, say("menu_again", language), "menu")

    if step is rules.NextStep.ASK_CHOICE:
        if state["choice_asked"] and not after_answer:
            return hand_off(
                "The customer will not be home and did not choose to cancel or move the visit.",
                "Call the customer and ask whether to cancel or move the visit.",
            )
        return {**ask(state, say("ask_choice", language), "choice"), "choice_asked": True}

    asked = state["detail_questions"]
    if asked >= rules.MAX_DETAIL_QUESTIONS and not after_answer:
        return missing_details_handoff(missing)
    if asked == 0 and choice == Choice.CONFIRM:
        start = say(
            "confirmed",
            language,
            slot=spoken_time(state["assigned_time_slot"], language),
            technician=state["assigned_technician"] or "",
        )
    elif asked == 0:
        start = say("new_time", language)
    else:
        start = say("still_need", language)
    question = f"{start} {ask_for_details(missing, state['appliance'], language)}"
    questions = max(asked, 1) if after_answer else asked + 1
    return {**ask(state, question, "details"), "detail_questions": questions}


def missing_details_handoff(missing: list[str]) -> Update:
    names = join_words([FIELD_NAMES[field] for field in missing], "English")
    return hand_off(
        f"The customer did not give {names}.",
        f"Call the customer and ask for {names}.",
        keep_confirmed=True,
    )


def end_early(state: CallState) -> Update:
    """The customer hung up or went silent. The outcome depends on what they had chosen."""
    response = state["customer_response"] or {}
    choice = state["choice"]
    if choice is None:
        # Every earlier reply was a wrong key, and this last "reply" is the hang-up itself.
        only_wrong_keys = 0 < state["wrong_keys"] == state["turn"] - 1
        if only_wrong_keys:
            decision, reason = Decision.INVALID_INPUT, "The customer pressed only wrong keys."
        elif response.get("type") == InputType.NO_ANSWER and state["turn"] == 1:
            decision, reason = Decision.NO_ANSWER, "The customer did not answer the call."
        else:
            decision, reason = (
                Decision.NO_ANSWER,
                "The call ended before the customer chose an option.",
            )
        no_answer = response.get("type") == InputType.NO_ANSWER
        status = CallStatus.NO_ANSWER if no_answer else CallStatus.HUNG_UP
        return {"call_status": status.value, **finish(state, decision, reason)}

    if choice == Choice.CONFIRM:
        update = missing_details_handoff(rules.missing_details(choice, state["repair_details"]))
    elif choice == Choice.RESCHEDULE:
        update = hand_off(
            "The call ended before a new time was agreed.",
            "Call the customer and agree on a new time.",
        )
    else:
        update = hand_off(
            "The customer will not be home, and the call ended before they chose what to do.",
            "Call the customer and ask whether to cancel or move the visit.",
        )
    return {"call_status": CallStatus.HUNG_UP.value, **update}
