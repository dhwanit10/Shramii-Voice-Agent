"""Runs simulated calls through the graph. The UI and the batch use only the functions here.

LangGraph saves every call in PostgreSQL under its call_id. So a call continues where it stopped,
even after a page refresh or a restart of the app.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock
from typing import Any, cast
from uuid import uuid4

import langsmith
import psycopg
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, StateSnapshot
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import export_langsmith_environment, get_settings
from app.db.common import DatabaseUnavailableError
from app.graph.build import build_graph
from app.graph.routing import WAIT_FOR_CUSTOMER
from app.graph.state import CallState, initial_state, last_question, now
from app.schemas import CustomerInput, InputType
from app.services import handoffs, queries

Graph = CompiledStateGraph[Any, Any, Any, Any]

POOL_TIMEOUT_SECONDS = 5
CALL_LOCK_NAMESPACE = 7402  # Different from the scheduling lock in scheduling.py.
_graph_lock = Lock()  # Streamlit uses several threads, but the pool must be opened only once.


@dataclass(frozen=True)
class CallView:
    """Everything the UI shows about one call."""

    call_id: str
    customer_id: str
    finished: bool
    awaiting: str | None  # menu, details, choice or offer
    transcript: list[dict[str, Any]]
    details: dict[str, Any] | None
    decision: dict[str, Any] | None
    visit: dict[str, Any] | None
    offered_slots: list[str]
    execution_logs: list[dict[str, Any]]
    current_node: str | None
    needs_human: bool
    error: str | None


def start_call(customer_id: str, *, call_id: str | None = None) -> CallView:
    """Call a customer. A customer who asked for no more calls is not called.

    `call_id` is only needed if the ID must be known before the call starts.
    """
    if queries.get_customer_visit(customer_id) is None:
        raise ValueError(f"Customer {customer_id} was not found.")
    call_id = call_id or new_call_id()
    with _clear_errors():
        _graph().invoke(initial_state(call_id, customer_id), _run_config(call_id, customer_id))
    return _view(call_id, _load(call_id))


def send_input(call_id: str, customer_input: CustomerInput) -> CallView:
    """Pass one customer action to the call. A finished call is returned unchanged.

    If two browser tabs answer the same question, only the first answer counts.
    """
    seen = _load(call_id)
    if not seen.values:
        raise ValueError("The call was not found. The demo data may have been reset.")
    if not seen.next:
        return _view(call_id, seen)

    config = _run_config(call_id, seen.values["customer_id"])
    with _clear_errors(), _call_lock(call_id):
        snapshot = _load(call_id)
        if _checkpoint_id(snapshot) != _checkpoint_id(seen):
            return _view(call_id, snapshot)  # Another tab answered while this one waited.
        if not snapshot.interrupts:
            # The app stopped in the middle of a step, so finish that step first.
            _graph().invoke(None, config)
            snapshot = _load(call_id)
        if snapshot.interrupts:
            reply = customer_input.model_dump(mode="json")
            _graph().invoke(Command(resume=reply), config)
        return _view(call_id, _load(call_id))


def get_call(call_id: str) -> CallView | None:
    """Return a call that is running or finished, or None if it is not saved."""
    snapshot = _load(call_id)
    return _view(call_id, snapshot) if snapshot.values else None


def run_scripted_call(
    customer_id: str, inputs: list[CustomerInput], *, trace_name: str | None = None
) -> CallView:
    """Run a whole call from a list of customer actions, as one LangSmith trace.

    If the script ends before the call does, the customer hangs up.
    """
    _graph()  # Turns tracing on or off before the parent trace starts.
    call_id = new_call_id()  # Chosen here, because the parent trace needs it from the start.
    script = [customer_input.model_dump(mode="json") for customer_input in inputs]
    with langsmith.trace(
        trace_name or f"Call to {customer_id}",
        inputs={"customer_id": customer_id, "script": script},
        metadata=trace_metadata(call_id, customer_id),
    ) as run:
        view = start_call(customer_id, call_id=call_id)
        for customer_input in inputs:
            if view.finished:
                break
            view = send_input(view.call_id, customer_input)
        if not view.finished:
            view = send_input(view.call_id, CustomerInput(type=InputType.HANGUP))
        run.end(outputs={"call_id": view.call_id, "decision": view.decision, "error": view.error})
    return view


def list_calls(limit: int = 50) -> list[dict[str, Any]]:
    """Return the finished calls, newest first."""
    return queries.list_calls(limit)


def get_call_log(call_id: str) -> dict[str, Any] | None:
    """Return the saved decision log of a finished call."""
    return handoffs.get_call_log(call_id)


# --- The graph and its saved calls ---


def _graph() -> Graph:
    with _graph_lock:
        return _open_graph()


@lru_cache
def _open_graph() -> Graph:
    """Connect the graph to PostgreSQL once. If this fails, the next call tries again."""
    export_langsmith_environment()
    settings = get_settings()
    settings.check_database_names()
    pool: ConnectionPool[psycopg.Connection[dict[str, Any]]] = ConnectionPool(
        settings.psycopg_conninfo(),
        min_size=1,
        max_size=4,
        timeout=POOL_TIMEOUT_SECONDS,
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": 0},
        check=ConnectionPool.check_connection,  # Replaces connections lost in a restart.
        open=True,
    )
    try:
        checkpointer = PostgresSaver(pool)
        checkpointer.setup()
    except Exception:
        pool.close()
        raise
    return build_graph(checkpointer)


@contextmanager
def _clear_errors() -> Iterator[None]:
    """Replace connection errors, whose text can name the host and user, with a safe message."""
    try:
        yield
    except psycopg.OperationalError:
        raise DatabaseUnavailableError(
            "PostgreSQL is not reachable, so the call cannot continue."
        ) from None


@contextmanager
def _call_lock(call_id: str) -> Iterator[None]:
    """Let only one input at a time change a call, even from another process of the app.

    The lock has its own connection, so waiting inputs cannot use up the graph's pool. It is
    always taken before the scheduling lock, never after it, so the two cannot deadlock.
    PostgreSQL frees it when the connection closes, also after a crash.
    """
    with psycopg.connect(get_settings().psycopg_conninfo(), autocommit=True) as connection:
        connection.execute(
            "SELECT pg_advisory_lock(%s, hashtext(%s))", [CALL_LOCK_NAMESPACE, call_id]
        )
        yield


def _checkpoint_id(snapshot: StateSnapshot) -> str | None:
    """Identifies the saved step. It changes whenever the call moves on."""
    return snapshot.config["configurable"].get("checkpoint_id")


def new_call_id() -> str:
    return f"call-{uuid4().hex[:12]}"


def trace_metadata(call_id: str, customer_id: str) -> dict[str, str]:
    """The labels of every LangSmith run of a call. Never add a name, phone number or address.

    LangSmith groups runs with the same thread_id, so all inputs of one call are shown together.
    """
    return {
        "thread_id": call_id,
        "call_id": call_id,
        "customer_id": customer_id,
        "gemini_model": get_settings().gemini_model,
    }


def _config(call_id: str) -> RunnableConfig:
    """Names the saved call to read."""
    return {"configurable": {"thread_id": call_id}}


def _run_config(call_id: str, customer_id: str) -> RunnableConfig:
    """Names the call to continue. LangChain copies the metadata to every step inside it."""
    return {
        **_config(call_id),
        "metadata": trace_metadata(call_id, customer_id),
        "run_name": "call_workflow",
    }


def _load(call_id: str) -> StateSnapshot:
    with _clear_errors():
        return _graph().get_state(_config(call_id))


def _view(call_id: str, snapshot: StateSnapshot) -> CallView:
    state = cast(CallState, snapshot.values)
    waiting = bool(snapshot.interrupts)
    logs = list(state["execution_logs"])
    if waiting:
        # The paused step is not in the saved logs yet, because it has not finished.
        question = {"awaiting": state["awaiting"], "question": last_question(state)}
        logs.append(
            {
                "node": WAIT_FOR_CUSTOMER,
                "status": "waiting",
                "started_at": snapshot.created_at or now(),
                "duration_ms": 0,
                "input": question,
                "output": {},
                "state_change": {},
                "error": None,
            }
        )
    return CallView(
        call_id=call_id,
        customer_id=state["customer_id"],
        finished=not snapshot.next,
        awaiting=state["awaiting"] if waiting else None,
        transcript=state["conversation_history"],
        details=state["repair_details"],
        decision=state["decision"],
        visit=queries.get_customer_visit(state["customer_id"]),
        offered_slots=state["offered_slots"] if waiting else [],
        execution_logs=logs,
        current_node=snapshot.next[0] if snapshot.next else None,
        needs_human=state["needs_human"],
        error=state["error"],
    )
