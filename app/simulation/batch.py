"""Calls all customers from data/batch_script.json, one after another.

The UI starts it with start_batch(), which works in a background thread, and then reads
batch_status(). Only one batch can run at a time.
"""

import json
import logging
import time
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Lock, Thread
from typing import Any

from app.config import PROJECT_ROOT, get_settings
from app.db import seed
from app.graph.node_log import safe_message
from app.schemas import CustomerInput, InputType
from app.services import queries
from app.simulation import runner

logger = logging.getLogger(__name__)

SCRIPT_FILE = PROJECT_ROOT / "data" / "batch_script.json"


class BatchRunningError(RuntimeError):
    """The batch is still running. The message is safe to show."""


@dataclass
class BatchRow:
    customer_id: str
    customer_name: str
    state: str = "waiting"  # waiting, running, done or failed
    call_id: str | None = None
    call_outcome: str | None = None  # The same value as visits.last_call_outcome
    visit_status: str | None = None
    details: dict[str, Any] | None = None
    decision: str | None = None
    reason: str | None = None
    needs_human: bool = False
    error: str | None = None


@dataclass
class BatchStatus:
    running: bool = False
    started_at: datetime | None = None
    finished_at: datetime | None = None
    rows: list[BatchRow] = field(default_factory=list)
    error: str | None = None


@dataclass(frozen=True)
class ScriptedCall:
    customer_id: str
    inputs: list[CustomerInput]

    @property
    def uses_llm(self) -> bool:
        return any(item.type is InputType.SPEECH for item in self.inputs)


_status = BatchStatus()
_lock = Lock()  # Protects _status, which the UI reads while the background thread changes it.


def start_batch() -> bool:
    """Reset the demo data and call everyone in the background. False if already running."""
    if not _begin():
        return False
    Thread(target=_work, args=(None,), name="batch-calls", daemon=True).start()
    return True


def run_batch(on_progress: Callable[[BatchRow], None] | None = None) -> list[BatchRow]:
    """Do the same work and wait for it. `on_progress` gets each row when it changes."""
    if not _begin():
        raise BatchRunningError("The batch is already running.")
    _work(on_progress)
    status = batch_status()
    if status.error:
        raise RuntimeError(status.error)
    return status.rows


def batch_status() -> BatchStatus:
    """Return a copy, so the caller never sees a row change while drawing it."""
    with _lock:
        return deepcopy(_status)


def reset_demo() -> None:
    """Reset the demo data, unless calls are running that still need it."""
    global _status
    if not _begin():
        raise BatchRunningError("Calls are running. Wait until they have finished, then reset.")
    try:
        seed.reset_demo_data()
    finally:
        with _lock:
            _status = BatchStatus()


def load_script() -> list[ScriptedCall]:
    calls = json.loads(SCRIPT_FILE.read_text(encoding="utf-8"))
    return [
        ScriptedCall(
            call["customer_id"], [CustomerInput.model_validate(item) for item in call["inputs"]]
        )
        for call in calls
    ]


def _begin() -> bool:
    """Mark the batch as running. Only one caller can succeed."""
    global _status
    with _lock:
        if _status.running:
            return False
        _status = BatchStatus(running=True, started_at=datetime.now(UTC))
        return True


def _work(on_progress: Callable[[BatchRow], None] | None) -> None:
    try:
        calls = load_script()
        seed.reset_demo_data()
        names = {call.customer_id: _customer_name(call.customer_id) for call in calls}
        with _lock:
            _status.rows = [BatchRow(id_, name) for id_, name in names.items()]
        pause = get_settings().batch_pause_seconds
        for number, call in enumerate(calls):
            _run_one(number, call, on_progress)
            if call.uses_llm and pause and number < len(calls) - 1:
                time.sleep(pause)
    except Exception as error:
        message = safe_message(error)
        logger.error("The batch stopped: %s", message)
        with _lock:
            _status.error = message
    finally:
        with _lock:
            _status.running = False
            _status.finished_at = datetime.now(UTC)


def _run_one(
    number: int, call: ScriptedCall, on_progress: Callable[[BatchRow], None] | None
) -> None:
    """Run one call. A failure is written in its row and never stops the other calls."""
    _update_row(number, on_progress, state="running")
    try:
        view = runner.run_scripted_call(call.customer_id, call.inputs)
    except Exception as error:
        message = safe_message(error)
        logger.error("The call to %s failed: %s", call.customer_id, message)
        _update_row(number, on_progress, state="failed", error=message)
        return
    decision = view.decision or {}
    _update_row(
        number,
        on_progress,
        state="done" if decision else "failed",
        call_id=view.call_id,
        call_outcome=decision.get("decision"),
        visit_status=view.visit["status"] if view.visit else None,
        details=view.details,
        decision=decision.get("decision"),
        reason=decision.get("reason"),
        needs_human=view.needs_human,
        error=view.error,
    )


def _update_row(
    number: int, on_progress: Callable[[BatchRow], None] | None, **changes: Any
) -> None:
    with _lock:
        row = _status.rows[number]
        for name, value in changes.items():
            setattr(row, name, value)
        copy = deepcopy(row)
    if on_progress:
        on_progress(copy)


def _customer_name(customer_id: str) -> str:
    customer = queries.get_customer_visit(customer_id)
    return customer["customer"] if customer else customer_id
