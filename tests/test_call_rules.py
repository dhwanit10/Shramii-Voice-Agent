"""The business rules of a call, without any database or AI."""

import pytest

from app.graph import rules
from app.graph.messages import TEXTS, TIMES, ask_for_details, say
from app.graph.rules import NextStep
from app.graph.state import Choice
from app.schemas import Intent, Slot
from app.services.scheduling import SLOT_WORDS
from tests.graph.conftest import turn

BOOKED = Slot.SLOT_09.value


def choose(current: Choice | None, awaiting: str = "details", **reply: object) -> Choice | None:
    intent = reply.pop("intent", Intent.GIVE_DETAILS)
    customer_turn = turn(intent, **reply)  # type: ignore[arg-type]
    offered = ["14:00-16:00", "16:00-18:00"] if awaiting == "offer" else []
    return rules.update_choice(
        current,
        customer_turn,
        wanted=rules.wanted_slot(customer_turn, offered),
        earlier_slot="11:00-13:00",
        booked_slot=BOOKED,
        awaiting=awaiting,
    )


@pytest.mark.parametrize(
    ("current", "awaiting", "intent", "slot", "expected"),
    [
        (None, "menu", Intent.CONFIRM, None, Choice.CONFIRM),
        (None, "menu", Intent.GIVE_DETAILS, None, None),
        (None, "menu", Intent.ACCEPT_OFFER, None, None),
        # A named time decides if the booked place can be kept.
        (None, "menu", Intent.CONFIRM, "morning", Choice.CONFIRM),
        (None, "menu", Intent.CONFIRM, "afternoon", Choice.RESCHEDULE),
        (Choice.CONFIRM, "details", Intent.GIVE_DETAILS, "evening", Choice.RESCHEDULE),
        (Choice.CONFIRM, "details", Intent.GIVE_DETAILS, None, Choice.CONFIRM),
        (Choice.UNDECIDED, "choice", Intent.GIVE_DETAILS, "evening", Choice.RESCHEDULE),
        # The last reply wins.
        (Choice.CONFIRM, "details", Intent.NOT_AVAILABLE, None, Choice.UNDECIDED),
        (Choice.CONFIRM, "details", Intent.CANCEL, None, Choice.CANCEL),
        (Choice.UNDECIDED, "choice", Intent.CONFIRM, None, Choice.CONFIRM),
        (Choice.UNDECIDED, "choice", Intent.DECLINE_OFFER, None, Choice.UNDECIDED),
        # Replies to an offer
        (Choice.RESCHEDULE, "offer", Intent.ACCEPT_OFFER, "14:00-16:00", Choice.RESCHEDULE),
        (Choice.RESCHEDULE, "offer", Intent.KEEP_CURRENT, None, Choice.CONFIRM),
        (Choice.RESCHEDULE, "offer", Intent.DECLINE_OFFER, None, Choice.WAITING_LIST),
        (Choice.RESCHEDULE, "offer", Intent.DECLINE_OFFER, "11:00-13:00", Choice.WAITING_LIST),
        (Choice.RESCHEDULE, "offer", Intent.DECLINE_OFFER, "14:00-16:00", Choice.WAITING_LIST),
        (Choice.RESCHEDULE, "offer", Intent.ASK_QUESTION, None, Choice.RESCHEDULE),
    ],
)
def test_choice_after_a_reply(
    current: Choice | None, awaiting: str, intent: Intent, slot: str | None, expected: Choice | None
) -> None:
    assert choose(current, awaiting, intent=intent, preferred_slot=slot) == expected


def test_a_refused_time_is_never_remembered_as_a_wish() -> None:
    refused = turn(Intent.DECLINE_OFFER, preferred_slot="16:00-18:00")
    assert rules.wanted_slot(refused, ["16:00-18:00"]) is None
    away = turn(Intent.NOT_AVAILABLE, preferred_slot="morning")
    assert rules.wanted_slot(away, []) is None
    # The slot the customer waits for is kept, but a change of mind clears an old one.
    keep = rules.slot_after_reply(BOOKED, None, Choice.RESCHEDULE, Choice.WAITING_LIST)
    assert keep == BOOKED
    assert rules.slot_after_reply(BOOKED, None, Choice.CONFIRM, Choice.RESCHEDULE) is None


def test_a_missing_value_never_erases_a_known_one() -> None:
    first = rules.merge_details(None, turn(problem="noise", landmark="temple").details)
    merged = rules.merge_details(first, turn(preferred_slot="evening", problem="smell").details)
    assert (merged["problem"], merged["landmark"]) == ("smell", "temple")
    assert merged["preferred_slot"] == "evening"


def test_order_of_the_last_checks() -> None:
    missing = ["landmark"]
    assert rules.next_step(Choice.CANCEL, "unclear", missing) is NextStep.DECIDE
    assert rules.next_step(Choice.UNDECIDED, "unclear", missing) is NextStep.ASK_CHOICE
    assert rules.next_step(Choice.CONFIRM, "unclear", missing) is NextStep.HAND_OFF_UNCLEAR
    assert rules.next_step(None, None, missing) is NextStep.ASK_MENU
    assert rules.next_step(Choice.CONFIRM, None, missing) is NextStep.ASK_DETAILS
    assert rules.next_step(Choice.CONFIRM, None, []) is NextStep.DECIDE


def test_only_a_reschedule_needs_a_time() -> None:
    details = {"problem": "noise", "landmark": "temple", "preferred_slot": None}
    assert rules.missing_details(Choice.CONFIRM, details) == []
    assert rules.missing_details(Choice.RESCHEDULE, details) == ["preferred_slot"]


def test_low_confidence_limit() -> None:
    assert rules.cannot_be_trusted(turn(confidence=0.59))
    assert rules.cannot_be_trusted(turn(confidence=0.6)) is None
    assert rules.cannot_be_trusted(turn(Intent.UNSUPPORTED))


def test_messages_match_the_assignment_and_exist_in_hindi() -> None:
    assert say("greeting", "English") == (
        "Hello, this is the home appliance repair service. Your repair visit is scheduled for "
        "tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule."
    )
    assert say("wrong_key", "English") == (
        "Sorry, that is not a valid option. Please press 1, 2, or 3."
    )
    assert set(TIMES) == {slot.value for slot in Slot} | set(SLOT_WORDS)
    assert ask_for_details(["problem", "landmark"], "microwave", "English") == (
        "Please tell me what is wrong with your microwave and a landmark near your home."
    )
    for key, (english, hindi) in TEXTS.items():
        if key.startswith("already_"):
            continue  # Said first in a call, when no Hindi has been heard yet.
        assert hindi, key
        # Both languages need the same values. The Hindi details question leaves out the appliance.
        for name in ("slot", "technician", "wanted", "slots", "current", "items"):
            assert (f"{{{name}}}" in english) == (f"{{{name}}}" in hindi), key
