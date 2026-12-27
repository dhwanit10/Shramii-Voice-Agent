"""The names of the nodes and the routes between them.

A node writes its choice in `next_node`. LangGraph then follows it, but only along a route
listed in ROUTES. Every agent and tool can also reach human_handoff, because an error in any of
them sends the call to a person.
"""

from langgraph.graph import END

from app.graph.state import CallState

CALLING_AGENT = "calling_agent"
WAIT_FOR_CUSTOMER = "wait_for_customer"
DETAIL_AGENT = "detail_agent"
DECISION_AGENT = "decision_agent"
RAG_TOOL = "rag_tool"
SCHEDULING_TOOL = "scheduling_tool"
HUMAN_HANDOFF = "human_handoff"
PERSISTENCE = "persistence"

ROUTES: dict[str, list[str]] = {
    CALLING_AGENT: [WAIT_FOR_CUSTOMER, DETAIL_AGENT, DECISION_AGENT, HUMAN_HANDOFF, PERSISTENCE],
    DETAIL_AGENT: [WAIT_FOR_CUSTOMER, RAG_TOOL, DECISION_AGENT, HUMAN_HANDOFF, PERSISTENCE],
    DECISION_AGENT: [SCHEDULING_TOOL, WAIT_FOR_CUSTOMER, HUMAN_HANDOFF],
    SCHEDULING_TOOL: [DECISION_AGENT, HUMAN_HANDOFF, PERSISTENCE],
    RAG_TOOL: [WAIT_FOR_CUSTOMER, DECISION_AGENT, HUMAN_HANDOFF],
}

# These steps always continue to the same place.
FIXED_ROUTES: dict[str, str] = {HUMAN_HANDOFF: PERSISTENCE, PERSISTENCE: END}


def chosen_route(state: CallState) -> str:
    return state["next_node"]


def route_reply(state: CallState) -> str:
    """The Calling Agent handles replies to the menu, and the Detail Agent all later ones."""
    return CALLING_AGENT if state["awaiting"] == "menu" else DETAIL_AGENT
