"""Builds the call workflow: the nodes and the routes between them."""

from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.graph.node_log import Node, logged
from app.graph.nodes.calling_agent import calling_agent
from app.graph.nodes.decision_agent import decision_agent
from app.graph.nodes.detail_agent import detail_agent
from app.graph.nodes.human_handoff import human_handoff
from app.graph.nodes.persistence import persistence
from app.graph.nodes.rag_tool import rag_tool
from app.graph.nodes.scheduling_tool import scheduling_tool
from app.graph.nodes.wait_for_customer import wait_for_customer
from app.graph.routing import (
    CALLING_AGENT,
    DECISION_AGENT,
    DETAIL_AGENT,
    FIXED_ROUTES,
    HUMAN_HANDOFF,
    PERSISTENCE,
    RAG_TOOL,
    ROUTES,
    SCHEDULING_TOOL,
    WAIT_FOR_CUSTOMER,
    chosen_route,
    route_reply,
)
from app.graph.state import CallState

NODES: dict[str, Node] = {
    CALLING_AGENT: calling_agent,
    DETAIL_AGENT: detail_agent,
    DECISION_AGENT: decision_agent,
    RAG_TOOL: rag_tool,
    SCHEDULING_TOOL: scheduling_tool,
    HUMAN_HANDOFF: human_handoff,
    PERSISTENCE: persistence,
}


def build_graph(checkpointer: BaseCheckpointSaver[Any]) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Compile the workflow. The checkpointer saves each call, so it can pause and continue."""
    graph = StateGraph(CallState)
    for name, node in NODES.items():
        graph.add_node(name, logged(name, node))
    graph.add_node(WAIT_FOR_CUSTOMER, wait_for_customer)

    graph.add_edge(START, CALLING_AGENT)
    graph.add_conditional_edges(WAIT_FOR_CUSTOMER, route_reply, [CALLING_AGENT, DETAIL_AGENT])
    for name, targets in ROUTES.items():
        graph.add_conditional_edges(name, chosen_route, targets)
    for name, target in FIXED_ROUTES.items():
        graph.add_edge(name, target)
    return graph.compile(checkpointer=checkpointer)


def mermaid_text() -> str:
    """The real graph as a Mermaid diagram."""
    return build_graph(InMemorySaver()).get_graph().draw_mermaid()
