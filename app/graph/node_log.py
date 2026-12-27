"""Wraps a node so that every run is logged and every error leads to a person, not to a crash."""

import logging
import traceback
from datetime import UTC, datetime
from time import perf_counter
from typing import Any, Protocol

from langgraph.errors import GraphBubbleUp

from app.config import ConfigError
from app.db.common import DatabaseUnavailableError
from app.graph.messages import say
from app.graph.routing import (
    CALLING_AGENT,
    DECISION_AGENT,
    DETAIL_AGENT,
    HUMAN_HANDOFF,
    PERSISTENCE,
    RAG_TOOL,
    SCHEDULING_TOOL,
)
from app.graph.state import CallState, Update, agent_line
from app.graph.steps import hand_off
from app.services.extraction import ExtractionError

logger = logging.getLogger(__name__)


class Node(Protocol):
    """The shape of every node function."""

    def __call__(self, state: CallState) -> Update: ...


# The state fields each node works with, shown as its input.
NODE_INPUTS: dict[str, tuple[str, ...]] = {
    CALLING_AGENT: ("customer_id", "customer_response"),
    DETAIL_AGENT: ("customer_response", "awaiting", "choice", "repair_details"),
    DECISION_AGENT: ("choice", "repair_details", "tool_result"),
    RAG_TOOL: ("rag_query",),
    SCHEDULING_TOOL: ("action",),
    HUMAN_HANDOFF: ("handoff",),
    PERSISTENCE: ("decision",),
}

# Fields whose change is worth showing as a state transition.
TRACKED = (
    "call_status",
    "visit_status",
    "assigned_time_slot",
    "assigned_technician",
    "customer_language",
    "choice",
    "awaiting",
    "needs_human",
)

SAFE_ERRORS = (ConfigError, DatabaseUnavailableError, ExtractionError)


def safe_message(error: BaseException) -> str:
    """Describe an error without its own text, which could contain a password or customer data."""
    if isinstance(error, SAFE_ERRORS):
        return str(error)  # These messages are written by this project.
    return f"Unexpected problem ({type(error).__name__})."


def logged(name: str, node: Node) -> Node:
    """Return the node with logging and error handling around it."""

    def run(state: CallState) -> Update:
        started_at, timer = datetime.now(UTC), perf_counter()
        error_message = None
        try:
            update = node(state)
        except GraphBubbleUp:
            raise  # This is how interrupt() pauses the graph. It is not an error.
        except Exception as error:
            error_message = safe_message(error)
            place = traceback.extract_tb(error.__traceback__)[-1]
            logger.error(
                "%s failed: %s (%s, line %s)", name, error_message, place.filename, place.lineno
            )
            update = after_error(name, state, error_message)
        entry = log_entry(name, state, update, started_at, perf_counter() - timer, error_message)
        return {**update, "execution_logs": [entry]}

    return run


def after_error(name: str, state: CallState, message: str) -> Update:
    if name == PERSISTENCE:
        return {"error": message}
    if name == HUMAN_HANDOFF:
        # The persistence node tries once more to save the case.
        text = say("technical_problem", state["customer_language"])
        return {"error": message, "needs_human": True, "conversation_history": [agent_line(text)]}
    return {
        "error": message,
        **hand_off(
            f"A technical problem stopped the call: {message}",
            "Read the transcript, then call the customer to finish the booking.",
        ),
    }


def log_entry(
    name: str,
    state: CallState,
    update: Update,
    started_at: datetime,
    seconds: float,
    error: str | None = None,
) -> dict[str, Any]:
    before: dict[str, Any] = dict(state)
    said = [line["text"] for line in update.get("conversation_history", [])]
    output = {
        key: value
        for key, value in update.items()
        if key not in ("conversation_history", "execution_logs", *TRACKED)
    }
    return {
        "node": name,
        "status": "failed" if error else "done",
        "started_at": started_at.isoformat(),
        "duration_ms": round(seconds * 1000),
        "input": {key: before[key] for key in NODE_INPUTS.get(name, ())},
        "output": {"said": said, **output} if said else output,
        "state_change": {
            key: {"from": before[key], "to": update[key]}
            for key in TRACKED
            if key in update and update[key] != before[key]
        },
        "error": error,
    }
