"""Fixtures for the workflow tests: prepared AI answers and a small driver for one call."""

from collections.abc import Iterator
from typing import Any

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pymongo.errors import ServerSelectionTimeoutError
from sqlalchemy import text

from app import rag
from app.db import mongo, postgres
from app.db.common import DatabaseUnavailableError
from app.graph.build import build_graph
from app.graph.state import initial_state
from app.schemas import CustomerTurn, Intent, RagResult, RagSource, RepairDetails
from app.services import extraction, queries
from app.simulation import runner

Answer = CustomerTurn | Exception


def turn(intent: Intent = Intent.GIVE_DETAILS, **changes: Any) -> CustomerTurn:
    """Build what the LLM returns. Changes can name CustomerTurn or RepairDetails fields."""
    fields: dict[str, Any] = {
        "customer_question": None,
        "confidence": 0.95,
        "slot_is_ambiguous": False,
    }
    details: dict[str, Any] = {
        "appliance": None,
        "problem": None,
        "landmark": None,
        "preferred_slot": None,
        "language": "English",
        "is_clear": True,
        "is_urgent": False,
        "needs_human": False,
        "reason": None,
    }
    for name, value in changes.items():
        (fields if name in fields else details)[name] = value
    return CustomerTurn(intent=intent, details=RepairDetails(**details), **fields)


FULL: dict[str, Any] = {"problem": "cooling_issue", "landmark": "railway station"}


def answered(text: str = "The visit takes about one hour.") -> RagResult:
    source = RagSource(source="faq.md", item_id="faq-visit-duration", text=text, score=0.2)
    return RagResult(answer=text, answered=True, sources=[source])


def not_answered() -> RagResult:
    text = "I don't have the confirmed price for that. I'll connect you with our service team."
    return RagResult(answer=text, answered=False, needs_human=True)


class StubAI:
    """Prepared answers instead of Gemini. A missing answer fails the test."""

    def __init__(self) -> None:
        self.turns: list[Answer] = []
        self.answers: list[RagResult | Exception] = []
        self.extract_calls: list[dict[str, Any]] = []
        self.questions: list[str] = []

    def extract_turn(self, text: str, **context: Any) -> CustomerTurn:
        self.extract_calls.append({"text": text, **context})
        return self._next(self.turns)

    def answer_question(self, question: str, language: str | None = None) -> RagResult:
        self.questions.append(question)
        return self._next(self.answers)

    @staticmethod
    def _next(prepared: list[Any]) -> Any:
        assert prepared, "The graph called the AI, but the test prepared no answer."
        result = prepared.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture(autouse=True)
def test_setup(fresh_db: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Start with the demo data, and send no traces from tests."""
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setattr(runner, "export_langsmith_environment", lambda: False)


@pytest.fixture
def ai(monkeypatch: pytest.MonkeyPatch) -> StubAI:
    stub = StubAI()
    monkeypatch.setattr(extraction, "extract_turn", stub.extract_turn)
    monkeypatch.setattr(rag, "answer_question", stub.answer_question)
    return stub


class Call:
    """Drives one call through a graph that keeps its state in memory."""

    def __init__(self, customer_id: str, call_id: str = "test-call") -> None:
        self.customer_id, self.call_id = customer_id, call_id
        self.graph = build_graph(InMemorySaver())
        self.config: RunnableConfig = {"configurable": {"thread_id": call_id}}
        self.graph.invoke(initial_state(call_id, customer_id), config=self.config)

    def press(self, key: str) -> "Call":
        return self.send({"type": "dtmf", "value": key})

    def say(self, text: str = "(prepared answer)") -> "Call":
        return self.send({"type": "speech", "value": text})

    def hang_up(self) -> "Call":
        return self.send({"type": "hangup", "value": None})

    def no_answer(self) -> "Call":
        return self.send({"type": "no_answer", "value": None})

    def send(self, reply: dict[str, Any]) -> "Call":
        assert not self.finished, "The call has already ended."
        self.graph.invoke(Command(resume=reply), self.config)
        return self

    @property
    def state(self) -> dict[str, Any]:
        return dict(self.graph.get_state(self.config).values)

    @property
    def finished(self) -> bool:
        return not self.graph.get_state(self.config).next

    @property
    def awaiting(self) -> str | None:
        return None if self.finished else self.state["awaiting"]

    @property
    def visit(self) -> dict[str, Any]:
        row = queries.get_customer_visit(self.customer_id)
        assert row is not None
        return row

    @property
    def said(self) -> str:
        """What the agent said after the customer's last reply."""
        lines: list[str] = []
        for line in reversed(self.state["conversation_history"]):
            if line["speaker"] == "customer":
                break
            lines.insert(0, line["text"])
        return " ".join(lines)

    @property
    def nodes(self) -> list[str]:
        return [entry["node"] for entry in self.state["execution_logs"]]

    def outcome(self) -> tuple[str, str, str | None]:
        """Visit status, decision and booked slot of a finished call."""
        assert self.finished
        visit, decision = self.visit, self.state["decision"]["decision"]
        assert visit["visit_id"] is None or visit["last_call_outcome"] == decision
        return visit["status"], decision, visit["slot"]


def count(table: str, where: str = "true") -> int:
    with postgres.transaction() as db:
        return int(db.scalar(text(f"SELECT count(*) FROM {table} WHERE {where}")) or 0)


@pytest.fixture
def mongo_down(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make every MongoDB read and write fail, as if the server were unreachable."""

    def fail_to_write(*_: object) -> None:
        raise ServerSelectionTimeoutError("secret-host.example")

    def fail_to_read(*_: object) -> None:
        raise DatabaseUnavailableError("MongoDB is not reachable.")

    with monkeypatch.context() as patch:
        patch.setattr(mongo, "upsert_document", fail_to_write)
        patch.setattr(mongo, "get_document", fail_to_read)
        patch.setattr(mongo, "find_human_cases", fail_to_read)
        yield
