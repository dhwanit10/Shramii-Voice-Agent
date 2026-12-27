"""The shared state of one call. Every node reads it and returns only the fields it changes.

LangGraph saves the state after each step, so it holds plain dicts, lists, texts and numbers only.
"""

import operator
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, TypedDict, cast

Update = dict[str, Any]  # The changed fields that a node returns


class Choice(StrEnum):
    """What the customer wants to happen with the visit."""

    CONFIRM = "confirm"
    CANCEL = "cancel"
    RESCHEDULE = "reschedule"
    WAITING_LIST = "waiting_list"
    UNDECIDED = "undecided"  # Not at home, but has not said whether to cancel or move the visit


class CallStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    NO_ANSWER = "no_answer"
    HUNG_UP = "hung_up"
    NOT_CALLED = "not_called"  # Blocked, because the customer asked for no more calls


class CallState(TypedDict):
    # Who is called
    call_id: str
    customer_id: str
    visit_id: int | None
    appliance: str | None

    # The conversation. operator.add makes LangGraph append new lines instead of replacing them.
    conversation_history: Annotated[list[dict[str, Any]], operator.add]
    customer_response: dict[str, Any] | None  # The latest {"type", "value"} still to be handled
    customer_language: str
    turn: int  # How many times the customer has replied
    call_status: str
    awaiting: str | None  # What the agent asked for: menu, details, choice or offer

    # What the customer wants
    extracted_information: dict[str, Any] | None  # The latest CustomerTurn from the LLM
    repair_details: dict[str, Any] | None  # RepairDetails merged from all replies
    choice: str | None
    unclear_reason: str | None
    offered_slots: list[str]  # In the order they were read out
    wrong_keys: int
    detail_questions: int  # How often the agent asked for the details
    choice_asked: bool

    # The booking
    visit_status: str | None
    assigned_technician: str | None
    assigned_time_slot: str | None

    # Answers and actions
    rag_query: str | None
    rag_answer: dict[str, Any] | None  # RagResult, including its sources
    action: dict[str, Any] | None  # What the Decision Agent tells the scheduling tool to do
    tool_result: dict[str, Any] | None  # Why the scheduling tool refused
    decision: dict[str, Any] | None  # DecisionResult

    # Handing the call to a person
    needs_human: bool
    human_handoff_reason: str | None
    handoff: dict[str, Any] | None  # The request made by another node
    handoff_case: dict[str, Any] | None  # The HandoffCase once it is saved

    # Running the graph
    next_node: str
    execution_logs: Annotated[list[dict[str, Any]], operator.add]
    mongo_error: str | None  # The call is safe in PostgreSQL but not in MongoDB yet
    error: str | None


def initial_state(call_id: str, customer_id: str) -> CallState:
    return CallState(
        call_id=call_id,
        customer_id=customer_id,
        visit_id=None,
        appliance=None,
        conversation_history=[],
        customer_response=None,
        customer_language="English",
        turn=0,
        call_status=CallStatus.IN_PROGRESS.value,
        awaiting=None,
        extracted_information=None,
        repair_details=None,
        choice=None,
        unclear_reason=None,
        offered_slots=[],
        wrong_keys=0,
        detail_questions=0,
        choice_asked=False,
        visit_status=None,
        assigned_technician=None,
        assigned_time_slot=None,
        rag_query=None,
        rag_answer=None,
        action=None,
        tool_result=None,
        decision=None,
        needs_human=False,
        human_handoff_reason=None,
        handoff=None,
        handoff_case=None,
        next_node="",
        execution_logs=[],
        mongo_error=None,
        error=None,
    )


def apply(state: CallState, update: Update) -> CallState:
    """Return the state as it will be after this update, in the same way LangGraph merges it."""
    merged = {**state, **update}
    for key in ("conversation_history", "execution_logs"):
        merged[key] = [*state[key], *update.get(key, [])]
    return cast(CallState, merged)


def now() -> str:
    return datetime.now(UTC).isoformat()


def agent_line(text: str) -> dict[str, Any]:
    return {"speaker": "agent", "text": text, "input_type": None, "at": now()}


def last_question(state: CallState) -> str:
    """The last thing the agent said."""
    for line in reversed(state["conversation_history"]):
        if line["speaker"] == "agent":
            return str(line["text"])
    return ""
