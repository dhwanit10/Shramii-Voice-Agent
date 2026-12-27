"""The 8 cases from the assignment.

Each case runs twice with the same checks: with prepared AI answers, and with the real Gemini API.
Run the real ones with: pytest -m live tests/graph/test_assignment_cases.py -s
"""

import re

import pytest

from app.db import mongo
from app.db.mongo import MongoCollection
from app.schemas import Intent
from app.services import handoffs
from app.simulation import runner
from tests.graph.conftest import FULL, Call, StubAI, answered, count, not_answered, turn

SLOT_09, SLOT_11, SLOT_14, SLOT_16 = "09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00"


@pytest.fixture(params=["prepared", pytest.param("live", marks=pytest.mark.live)])
def ai_or_live(request: pytest.FixtureRequest) -> StubAI:
    """Return the stub, or an unused stub when the real Gemini API is used."""
    if request.param == "live":
        return StubAI()
    stub: StubAI = request.getfixturevalue("ai")
    return stub


def show(call: Call) -> None:
    """Print what really happened. Visible with pytest -s."""
    print()
    for line in call.state["conversation_history"]:
        print(f"  {line['speaker']}: {line['text']}")
    print("  extracted:", call.state["extracted_information"])
    print(
        "  decision:", call.state["decision"], "| visit:", call.visit["status"], call.visit["slot"]
    )


def saved_transcript() -> str:
    """The transcript stored in MongoDB."""
    document = mongo.get_document(MongoCollection.CALL_TRANSCRIPTS, "test-call")
    assert document is not None
    return " ".join(line["text"] for line in document["transcript"])


def test_case_1_wrong_key(ai: StubAI) -> None:
    call = Call("C101").press("7")
    assert call.said == "Sorry, that is not a valid option. Please press 1, 2, or 3."
    assert call.awaiting == "menu"
    assert count("call_responses", "input_value = '7' AND NOT is_valid") == 1
    assert (call.visit["status"], call.visit["slot"]) == ("pending_confirmation", SLOT_09)


def test_case_2_no_answer(ai: StubAI) -> None:
    call = Call("C106").no_answer()
    assert call.state["call_status"] == "no_answer"
    assert call.outcome() == ("pending_confirmation", "no_answer", SLOT_11)
    assert count("call_responses", "input_type = 'no_answer'") == 1
    log = mongo.get_document(MongoCollection.AGENT_DECISION_LOGS, "test-call")
    assert log is not None and log["call_status"] == "no_answer"


def test_case_3_not_at_home_after_confirming(ai_or_live: StubAI) -> None:
    ai_or_live.turns = [turn(Intent.NOT_AVAILABLE)]
    call = Call("C101").press("1")
    assert call.visit["status"] == "confirmed"
    call.say("Actually, I will not be home.")
    show(call)
    assert (call.visit["status"], call.visit["slot"]) == ("pending_confirmation", SLOT_09)
    assert call.awaiting == "choice"
    assert "cancel it or move it" in call.said


def test_case_4_unclear_time(ai_or_live: StubAI) -> None:
    ai_or_live.turns = [
        turn(
            preferred_slot="after_lunch",
            slot_is_ambiguous=True,
            is_clear=False,
            needs_human=True,
            reason="Preferred time slot is ambiguous",
        )
    ]
    call = Call("C109").say("Come sometime after lunch, maybe.")
    show(call)
    assert call.outcome() == ("under_review", "human_handoff", SLOT_16)
    assert call.state["repair_details"]["preferred_slot"] == "after_lunch"
    assert call.state["repair_details"]["is_clear"] is False


def test_case_5_full_slot(ai_or_live: StubAI) -> None:
    ai_or_live.turns = [
        turn(Intent.RESCHEDULE, preferred_slot=SLOT_09, **FULL),
        turn(Intent.ACCEPT_OFFER, preferred_slot=SLOT_16),
    ]
    call = Call("C107").press("3")
    call.say("Water is leaking from my RO purifier near Bopal lake. Can you come between 9 and 11?")
    show(call)
    assert call.awaiting == "offer"
    assert call.state["offered_slots"] == [SLOT_14, SLOT_16]
    assert "no free place in 9 to 11 AM" in call.said
    assert call.visit["slot"] == SLOT_11  # Nothing was changed yet.
    call.say("The second one is fine.")
    show(call)
    assert call.outcome() == ("rescheduled", "scheduled", SLOT_16)
    assert count("technician_schedule", "status = 'active' AND slot = '09:00-11:00'") == 3


def test_case_6_burning_smell(ai_or_live: StubAI) -> None:
    call = Call("C104").say("A burning smell is coming from my appliance.")
    show(call)
    assert call.outcome() == ("under_review", "human_handoff", SLOT_11)
    assert call.state["decision"]["priority"] == "urgent"
    assert "switch off the power" in call.said
    assert handoffs.list_handoffs()[0]["priority"] == "urgent"
    assert "scheduling_tool" not in call.nodes


def test_case_7_unknown_price(ai_or_live: StubAI) -> None:
    ai_or_live.turns = [
        turn(Intent.ASK_QUESTION, customer_question="How much will the repair cost?")
    ]
    ai_or_live.answers = [not_answered()]
    call = Call("C108").press("1").say("How much will the repair cost?")
    show(call)
    assert "rag_tool" in call.nodes
    assert call.outcome() == ("confirmed", "human_handoff", SLOT_14)
    assert "don't have the confirmed price" in call.said
    assert not re.search(r"₹|rupee|\b\d{3,}\b", call.said, re.IGNORECASE)


def test_case_8_do_not_call(ai_or_live: StubAI) -> None:
    call = Call("C110").say("Do not call me again.")
    show(call)
    assert call.outcome() == ("pending_confirmation", "opted_out", SLOT_16)
    assert call.visit["do_not_call"]
    assert "Do not call me again." in saved_transcript()
    later = runner.start_call("C110")
    assert later.finished
    assert later.transcript == []
    assert later.decision is not None and later.decision["decision"] == "opted_out"


def test_change_of_mind_with_a_question_loses_neither(ai_or_live: StubAI) -> None:
    """The example from the plan for the order of checks."""
    ai_or_live.turns = [
        turn(Intent.NOT_AVAILABLE, customer_question="Is there a cancellation fee?")
    ]
    ai_or_live.answers = [answered("Cancelling is free.")]
    call = Call("C101").press("1").say("I won't be home, is there a cancellation fee?")
    show(call)
    assert "rag_tool" in call.nodes
    assert "free" in call.said
    assert (call.visit["status"], call.awaiting) == ("pending_confirmation", "choice")
