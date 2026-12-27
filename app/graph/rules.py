"""The business rules of a call, as pure functions. They use no LLM and no database.

The LLM only says what a reply means. These rules decide what happens because of it.
"""

from enum import StrEnum
from typing import Any

from app.graph.state import Choice
from app.schemas import CustomerTurn, Intent, RepairDetails
from app.services.scheduling import slots_for

MIN_CONFIDENCE = 0.6
MAX_WRONG_KEYS = 3
MAX_TURNS = 8  # A call with more replies goes to a person, so it can never loop forever.
MAX_DETAIL_QUESTIONS = 2  # The first question and one reminder.
MAX_OFFERED_SLOTS = 2

KEY_CHOICES = {"1": Choice.CONFIRM, "2": Choice.CANCEL, "3": Choice.RESCHEDULE}


class NextStep(StrEnum):
    DECIDE = "decide"
    ASK_CHOICE = "ask_choice"
    HAND_OFF_UNCLEAR = "hand_off_unclear"
    ASK_MENU = "ask_menu"
    ASK_DETAILS = "ask_details"


def cannot_be_trusted(turn: CustomerTurn) -> str | None:
    """Return why a person must read this reply, or None if the agent can continue."""
    if turn.confidence < MIN_CONFIDENCE:
        return "The customer's reply was understood with low confidence."
    if turn.intent is Intent.UNSUPPORTED:
        return "The customer asked for something the agent cannot do."
    return None


def wanted_slot(turn: CustomerTurn, offered_slots: list[str]) -> str | None:
    """Return the time the customer asks for in this reply, if there is one.

    A time mentioned while refusing something is not a wish, so it must never be booked.
    """
    slot = turn.details.preferred_slot
    if turn.intent in (Intent.NOT_AVAILABLE, Intent.CANCEL, Intent.KEEP_CURRENT):
        return None
    if turn.intent is Intent.DECLINE_OFFER and slot in offered_slots:
        return None
    return slot


def update_choice(
    current: str | None,
    turn: CustomerTurn,
    *,
    wanted: str | None,
    earlier_slot: str | None,
    booked_slot: str | None,
    awaiting: str | None,
) -> Choice | None:
    """Return the customer's choice after this reply. A later reply always wins."""
    if turn.intent is Intent.CANCEL:
        return Choice.CANCEL
    if turn.intent is Intent.NOT_AVAILABLE:
        return Choice.UNDECIDED
    if turn.intent is Intent.KEEP_CURRENT:
        return Choice.CONFIRM
    if turn.intent is Intent.RESCHEDULE:
        return Choice.RESCHEDULE
    if (
        turn.intent is Intent.DECLINE_OFFER
        and awaiting == "offer"
        and wanted in (None, earlier_slot)
    ):
        return Choice.WAITING_LIST

    # Naming a time that does not fit the booked place means moving, even after "yes".
    if slots_for(wanted):
        return Choice.CONFIRM if booked_slot in slots_for(wanted) else Choice.RESCHEDULE
    if turn.intent is Intent.CONFIRM:
        return Choice.CONFIRM
    return Choice(current) if current else None


def merge_details(old: dict[str, Any] | None, new: RepairDetails) -> dict[str, Any]:
    """Add the new details to the earlier ones. A missing value never erases a known one."""
    merged = new.model_dump(mode="json")
    for field in ("appliance", "problem", "landmark", "preferred_slot"):
        if merged[field] is None and old:
            merged[field] = old[field]
    return merged


def slot_after_reply(
    earlier: str | None, wanted: str | None, old_choice: str | None, new_choice: str | None
) -> str | None:
    """Return the slot to remember. After a change of mind, an earlier slot no longer counts."""
    if wanted:
        return wanted
    if new_choice != old_choice and new_choice != Choice.WAITING_LIST:
        return None
    return earlier


def why_unclear(turn: CustomerTurn, text: str, awaiting: str | None) -> str | None:
    """Return why the reply cannot be acted on, written for our staff, or None if it is clear."""
    accepted_nothing = (
        turn.intent is Intent.ACCEPT_OFFER
        and awaiting != "offer"
        and turn.details.preferred_slot is None
    )
    if accepted_nothing:
        return None  # Only an "okay" to a normal question, so the agent simply asks again.
    if turn.slot_is_ambiguous:
        return f'The customer gave an unclear time: "{shorten(text)}"'
    if not turn.details.is_clear:
        return f'The customer gave an unclear reply: "{shorten(text)}"'
    return None


def missing_details(choice: str | None, details: dict[str, Any] | None) -> list[str]:
    """Return the details still needed. Only a customer who wants to move must name a time."""
    needed = ["problem", "landmark"]
    if choice == Choice.RESCHEDULE:
        needed.insert(0, "preferred_slot")
    return [field for field in needed if not (details or {}).get(field)]


def next_step(choice: str | None, unclear_reason: str | None, missing: list[str]) -> NextStep:
    """The last checks on a reply, in their fixed order.

    Danger, do-not-call, low confidence and questions are checked before this.
    """
    if choice == Choice.CANCEL:
        return NextStep.DECIDE
    if choice == Choice.UNDECIDED:
        return NextStep.ASK_CHOICE
    if unclear_reason:
        return NextStep.HAND_OFF_UNCLEAR
    if choice is None:
        return NextStep.ASK_MENU
    if missing:
        return NextStep.ASK_DETAILS
    return NextStep.DECIDE


def shorten(text: str, limit: int = 120) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else f"{text[:limit].rstrip()}..."
