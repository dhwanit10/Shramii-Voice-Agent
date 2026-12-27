"""Waits for the customer. interrupt() pauses the graph until the next key press or reply.

LangGraph runs this node again from its start when the call continues. So nothing here may save
data, and it is not wrapped by node_log, which only handles real errors.
"""

from langgraph.types import interrupt

from app.graph.routing import WAIT_FOR_CUSTOMER
from app.graph.state import CallState, Update, last_question, now
from app.schemas import InputType

EVENTS = {
    InputType.NO_ANSWER: "The customer did not answer.",
    InputType.HANGUP: "The customer hung up.",
}


def wait_for_customer(state: CallState) -> Update:
    question = last_question(state)
    reply = interrupt({"awaiting": state["awaiting"], "question": question})

    line = {
        "speaker": "customer",
        "text": EVENTS.get(reply["type"]) or reply["value"],
        "input_type": reply["type"],
        "at": now(),
    }
    log = {
        "node": WAIT_FOR_CUSTOMER,
        "status": "done",
        "started_at": now(),
        "duration_ms": 0,
        "input": {"awaiting": state["awaiting"], "question": question},
        "output": {"customer_response": reply},
        "state_change": {},
        "error": None,
    }
    return {
        "customer_response": reply,
        "turn": state["turn"] + 1,
        "conversation_history": [line],
        "execution_logs": [log],
    }
