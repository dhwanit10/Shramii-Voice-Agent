"""Persistence: saves the finished call in PostgreSQL and sends its documents to MongoDB.

If MongoDB is down, the documents stay in the outbox and are sent after a later call.
"""

from datetime import UTC, datetime
from time import perf_counter

from app.db import outbox
from app.db.postgres import transaction
from app.graph.node_log import log_entry, logger, safe_message
from app.graph.nodes.human_handoff import save_case
from app.graph.routing import PERSISTENCE
from app.graph.saving import save_documents, save_outcome
from app.graph.state import CallState, CallStatus, Update, apply


def persistence(state: CallState) -> Update:
    started_at, timer = datetime.now(UTC), perf_counter()
    update: Update = {}
    with transaction() as db:
        if state["handoff"] and state["handoff_case"] is None:
            update = save_case(db, state)  # The handoff step failed, so try once more.
        if state["call_status"] == CallStatus.IN_PROGRESS:
            update["call_status"] = CallStatus.COMPLETED.value
        # The saved log should also show this last step.
        entry = log_entry(PERSISTENCE, state, update, started_at, perf_counter() - timer)
        final_state = apply(state, {**update, "execution_logs": [entry]})
        save_outcome(db, final_state)
        save_documents(db, final_state)

    return {**update, "mongo_error": send_to_mongo()}


def send_to_mongo() -> str | None:
    """Send the waiting documents. The call is already saved, so a problem is only reported."""
    try:
        return outbox.deliver_pending().error
    except Exception as error:
        message = safe_message(error)
        logger.warning("The documents were not sent to MongoDB yet: %s", message)
        return message
