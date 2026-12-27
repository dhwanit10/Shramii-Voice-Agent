"""Every route and final outcome of the workflow. Gemini is replaced by prepared answers."""

import pytest
from sqlalchemy import text

from app.db import mongo, outbox, postgres
from app.db.mongo import MongoCollection
from app.graph.build import mermaid_text
from app.graph.nodes import detail_agent as detail_module
from app.graph.nodes import human_handoff as handoff_module
from app.graph.nodes import persistence as persistence_module
from app.graph.nodes.detail_agent import detail_agent
from app.graph.nodes.human_handoff import human_handoff
from app.graph.nodes.persistence import persistence
from app.graph.nodes.scheduling_tool import scheduling_tool
from app.graph.state import CallState, apply
from app.schemas import Intent
from app.services import handoffs, queries, scheduling
from app.services.extraction import ExtractionError
from app.services.scheduling import ResultCode, ScheduleResult
from tests.graph.conftest import FULL, Call, StubAI, answered, count, not_answered, turn

SLOT_09, SLOT_11, SLOT_14, SLOT_16 = "09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00"


def only_case(call_id: str = "test-call") -> dict[str, object]:
    cases = [case for case in handoffs.list_handoffs() if case["call_id"] == call_id]
    assert len(cases) == 1
    return cases[0]


def run_sql(statement: str) -> None:
    with postgres.transaction() as db:
        db.execute(text(statement))


# --- Confirm ---------------------------------------------------------------------------------


def test_confirm_with_details_is_scheduled(ai: StubAI) -> None:
    call = Call("C101").press("1")
    # Key 1 confirms at once, before any details are known.
    assert call.visit["status"] == "confirmed"
    assert "confirmed for 9 to 11 AM with Ramesh Patel" in call.said
    assert "what is wrong with your refrigerator and a landmark" in call.said
    assert call.awaiting == "details"

    ai.turns = [turn(**FULL)]
    call.say()
    assert call.outcome() == ("confirmed", "scheduled", SLOT_09)
    assert call.visit["problem"] == "cooling_issue"
    assert not call.visit["needs_human"]
    assert call.state["decision"]["reason"] == (
        "The customer confirmed the visit for 09:00-11:00 with Ramesh Patel."
    )
    assert call.nodes == [
        "calling_agent", "wait_for_customer", "calling_agent", "detail_agent",
        "wait_for_customer", "detail_agent", "decision_agent", "scheduling_tool", "persistence",
    ]  # fmt: skip
    assert call.state["call_status"] == "completed"


def test_the_details_are_asked_once_more_and_merged(ai: StubAI) -> None:
    ai.turns = [turn(problem="noise"), turn(landmark="temple")]
    call = Call("C101").press("1").say()
    assert call.said == (
        "Thank you. I need a little more. Please tell me a landmark near your home."
    )
    call.say()
    assert call.outcome() == ("confirmed", "scheduled", SLOT_09)
    assert (call.visit["problem"], call.visit["landmark"]) == ("noise", "temple")
    # The LLM gets the question, the booking and what is already known.
    assert ai.extract_calls[1]["known_details"]["problem"] == "noise"
    assert ai.extract_calls[1]["booked_slot"] == SLOT_09
    assert "landmark" in ai.extract_calls[1]["agent_question"]


def test_missing_details_go_to_a_person_and_the_visit_stays_confirmed(ai: StubAI) -> None:
    ai.turns = [turn(problem="noise"), turn()]
    call = Call("C101").press("1").say().say()
    assert call.outcome() == ("confirmed", "human_handoff", SLOT_09)
    assert call.visit["needs_human"]
    assert only_case()["reason"] == "The customer did not give a landmark."
    assert only_case()["problem"] == "noise"


def test_confirming_with_speech_at_the_menu(ai: StubAI) -> None:
    ai.turns = [turn(Intent.CONFIRM, **FULL)]
    call = Call("C101").say()
    assert call.outcome() == ("confirmed", "scheduled", SLOT_09)
    assert call.nodes[1:4] == ["wait_for_customer", "calling_agent", "detail_agent"]


def test_confirming_with_a_time_that_fits_keeps_the_place(ai: StubAI) -> None:
    ai.turns = [turn(Intent.CONFIRM, preferred_slot="morning", **FULL)]
    assert Call("C101").say().outcome() == ("confirmed", "scheduled", SLOT_09)


def test_confirming_with_another_time_moves_the_visit(ai: StubAI) -> None:
    ai.turns = [turn(preferred_slot="evening", **FULL)]
    call = Call("C101").press("1").say()
    assert call.outcome() == ("rescheduled", "scheduled", SLOT_16)


def test_details_without_a_choice_repeat_the_menu(ai: StubAI) -> None:
    ai.turns = [turn(**FULL)]
    call = Call("C101").say()
    assert call.awaiting == "menu"
    assert "Would you like to keep tomorrow's visit?" in call.said
    assert call.visit["status"] == "pending_confirmation"
    # The details were kept, so confirming now is enough.
    assert call.press("1").outcome() == ("confirmed", "scheduled", SLOT_09)


# --- Cancel ----------------------------------------------------------------------------------


def test_cancel_with_a_key_fills_the_place(ai: StubAI) -> None:
    call = Call("C102").press("2")
    assert call.outcome() == ("cancelled", "cancelled", None)
    assert "Deepak Chauhan got the free place at 09:00-11:00." in call.state["decision"]["reason"]
    waiting = queries.get_customer_visit("C111")
    assert waiting is not None
    assert (waiting["status"], waiting["slot"]) == ("pending_confirmation", SLOT_09)
    assert call.nodes[-3:] == ["decision_agent", "scheduling_tool", "persistence"]


def test_cancel_after_confirming(ai: StubAI) -> None:
    ai.turns = [turn(Intent.CANCEL)]
    assert Call("C101").press("1").say().outcome() == ("cancelled", "cancelled", None)


# --- Reschedule, offers and the waiting list -------------------------------------------------


def test_reschedule_to_a_free_time(ai: StubAI) -> None:
    call = Call("C103").press("3")
    assert call.visit["status"] == "reschedule_requested"
    assert "which time you prefer tomorrow" in call.said
    ai.turns = [turn(Intent.RESCHEDULE, preferred_slot="afternoon", **FULL)]
    call.say()
    assert call.outcome() == ("rescheduled", "scheduled", SLOT_14)
    assert "2 to 4 PM tomorrow with Sunita Yadav" in call.said


def offer_call(ai: StubAI) -> Call:
    """C107 has 11:00 and asks for 09:00, which is full."""
    ai.turns = [turn(Intent.RESCHEDULE, preferred_slot=SLOT_09, **FULL)]
    call = Call("C107").press("3").say()
    assert call.awaiting == "offer"
    assert call.state["offered_slots"] == [SLOT_14, SLOT_16]
    assert "2 to 4 PM or 4 to 6 PM" in call.said
    assert call.visit["slot"] == SLOT_11  # The current place is still held.
    return call


def test_full_time_offers_two_real_free_times(ai: StubAI) -> None:
    call = offer_call(ai)
    assert call.nodes[-4:] == [
        "detail_agent",
        "decision_agent",
        "scheduling_tool",
        "decision_agent",
    ]
    ai.turns = [turn(Intent.ACCEPT_OFFER, preferred_slot=SLOT_16)]
    call.say("the second one")
    assert ai.extract_calls[-1]["offered_slots"] == [SLOT_14, SLOT_16]
    assert call.outcome() == ("rescheduled", "scheduled", SLOT_16)


def test_keeping_the_current_time_after_an_offer(ai: StubAI) -> None:
    call = offer_call(ai)
    ai.turns = [turn(Intent.KEEP_CURRENT)]
    assert call.say().outcome() == ("confirmed", "scheduled", SLOT_11)


@pytest.mark.parametrize("named_slot", [None, SLOT_16])
def test_declining_every_offer_joins_the_waiting_list(ai: StubAI, named_slot: str | None) -> None:
    call = offer_call(ai)
    ai.turns = [turn(Intent.DECLINE_OFFER, preferred_slot=named_slot)]
    call.say()
    assert call.outcome() == ("waiting_list", "waiting_list", None)
    assert call.visit["waiting_for"] == SLOT_09
    assert "waiting list for 9 to 11 AM" in call.said


def test_another_full_time_gives_a_new_offer(ai: StubAI) -> None:
    ai.turns = [
        turn(Intent.RESCHEDULE, preferred_slot=SLOT_09, **FULL),
        turn(Intent.DECLINE_OFFER, preferred_slot=SLOT_11),
    ]
    call = Call("C109").press("3").say()  # C109 has 16:00, so only 14:00 is offered.
    assert call.state["offered_slots"] == [SLOT_14]
    call.say("No, what about 11?")
    assert call.awaiting == "offer"
    assert "no free place in 11 AM to 1 PM" in call.said


def test_nothing_free_offers_the_waiting_list(ai: StubAI) -> None:
    run_sql("UPDATE technicians SET is_active = false WHERE technician_id = 'T3'")
    ai.turns = [turn(Intent.RESCHEDULE, preferred_slot=SLOT_09, **FULL)]
    call = Call("C104").press("3").say()
    assert call.awaiting == "offer"
    assert call.state["offered_slots"] == []
    assert "no other time is free" in call.said
    ai.turns = [turn(Intent.DECLINE_OFFER)]
    assert call.say().outcome() == ("waiting_list", "waiting_list", None)


def test_a_place_that_becomes_free_during_the_offer_is_booked(ai: StubAI) -> None:
    run_sql("UPDATE waiting_list SET status = 'closed'")
    call = offer_call(ai)
    run_sql("""
        UPDATE technician_schedule SET status = 'released', released_at = now()
        WHERE technician_id = 'T1' AND slot = '09:00-11:00'
    """)
    ai.turns = [turn(Intent.DECLINE_OFFER)]
    call.say("I will wait for 9")
    assert call.outcome() == ("rescheduled", "scheduled", SLOT_09)
    assert call.nodes[-5:] == [
        "decision_agent", "scheduling_tool", "decision_agent", "scheduling_tool", "persistence",
    ]  # fmt: skip


def test_waiting_customer_who_gets_a_place_at_once_is_confirmed(ai: StubAI) -> None:
    """C107 joins the list for 09:00. That frees 11:00 for C101, whose 09:00 goes to C107."""
    run_sql("UPDATE waiting_list SET status = 'closed'")
    run_sql("""
        INSERT INTO waiting_list (customer_id, visit_id, service_date, appliance, preferred_slot)
        SELECT customer_id, visit_id, service_date, appliance, '11:00-13:00'
        FROM visits WHERE customer_id = 'C101'
    """)
    call = offer_call(ai)
    ai.turns = [turn(Intent.DECLINE_OFFER)]
    assert call.say().outcome() == ("confirmed", "scheduled", SLOT_09)


# --- Change of mind --------------------------------------------------------------------------


def test_not_at_home_withdraws_the_confirmation_and_asks_once(ai: StubAI) -> None:
    ai.turns = [turn(Intent.NOT_AVAILABLE), turn(is_clear=False, reason="Unsure.")]
    call = Call("C101").press("1").say()
    assert call.awaiting == "choice"
    assert (call.visit["status"], call.visit["slot"]) == ("pending_confirmation", SLOT_09)
    call.say()
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (turn(Intent.CANCEL), ("cancelled", "cancelled", None)),
        (turn(Intent.CONFIRM, **FULL), ("confirmed", "scheduled", SLOT_09)),
        (
            turn(Intent.RESCHEDULE, preferred_slot="evening", **FULL),
            ("rescheduled", "scheduled", SLOT_16),
        ),
    ],
)
def test_answers_to_cancel_or_reschedule(
    ai: StubAI, answer: detail_module.extraction.CustomerTurn, expected: tuple[str, str, str | None]
) -> None:
    ai.turns = [turn(Intent.NOT_AVAILABLE), answer]
    assert Call("C101").press("1").say().say().outcome() == expected


def test_an_old_time_is_forgotten_after_a_change_of_mind(ai: StubAI) -> None:
    ai.turns = [
        turn(preferred_slot=SLOT_09, problem="noise"),
        turn(Intent.RESCHEDULE, landmark="temple"),
    ]
    call = Call("C101").press("1").say().say()
    assert call.awaiting == "details"
    assert "which time you prefer" in call.said


# --- Order of checks -------------------------------------------------------------------------


def test_question_after_a_change_of_mind_loses_neither(ai: StubAI) -> None:
    """ "I won't be home, is there a cancellation fee?" """
    ai.turns = [
        turn(
            Intent.NOT_AVAILABLE, customer_question="Is there a cancellation fee?", landmark="lake"
        )
    ]
    ai.answers = [answered("Cancelling is free.")]
    call = Call("C101").press("1").say()
    assert call.nodes[-2:] == ["detail_agent", "rag_tool"]
    assert call.visit["status"] == "pending_confirmation"  # Withdrawn before the answer
    assert call.visit["landmark"] == "lake"
    assert call.awaiting == "choice"
    assert call.said.startswith("Cancelling is free. I understand, so the visit is not confirmed.")
    ai.turns = [turn(Intent.CANCEL)]
    assert call.say().outcome() == ("cancelled", "cancelled", None)


def test_cancel_with_a_question_is_answered_and_then_cancelled(ai: StubAI) -> None:
    ai.turns = [turn(Intent.CANCEL, customer_question="Is cancelling free?")]
    ai.answers = [answered("Yes, it is free.")]
    call = Call("C101").say()
    assert call.outcome() == ("cancelled", "cancelled", None)
    assert call.nodes[-4:] == ["rag_tool", "decision_agent", "scheduling_tool", "persistence"]


def test_question_comes_before_an_unclear_time(ai: StubAI) -> None:
    unclear = {"preferred_slot": "after_lunch", "slot_is_ambiguous": True, "is_clear": False}
    ai.turns = [turn(Intent.ASK_QUESTION, customer_question="How long does it take?", **unclear)]
    ai.answers = [answered()]
    call = Call("C101").say("After lunch, maybe. How long does it take?")
    assert ai.questions == ["How long does it take?"]
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)
    assert only_case()["reason"] == (
        'The customer gave an unclear time: "After lunch, maybe. How long does it take?"'
    )


def test_danger_comes_before_everything_and_uses_no_llm(ai: StubAI) -> None:
    text = "Smoke is coming out! Cancel it, how much is it, and never call me again"
    call = Call("C101").press("1").say(text)
    assert ai.extract_calls == []
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)
    assert only_case()["priority"] == "urgent"
    assert call.visit["do_not_call"]  # The second wish is not lost.
    assert "switch off the power" in call.said


def test_danger_found_only_by_the_llm(ai: StubAI) -> None:
    ai.turns = [turn(is_urgent=True, needs_human=True, problem="sparks", reason="Sparks seen.")]
    call = Call("C101").say("bright flashes behind the fridge")
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)
    assert (only_case()["priority"], only_case()["problem"]) == ("urgent", "sparks")
    assert "switch off the power" in call.said


def test_opt_out_comes_before_low_confidence(ai: StubAI) -> None:
    ai.turns = [turn(Intent.OPT_OUT, confidence=0.3)]
    call = Call("C101").press("1").say()
    assert call.outcome() == ("confirmed", "opted_out", SLOT_09)
    assert call.visit["do_not_call"]
    assert call.nodes[-2:] == ["detail_agent", "persistence"]


@pytest.mark.parametrize(
    "reply",
    [turn(Intent.CONFIRM, confidence=0.4, customer_question="Price?"), turn(Intent.UNSUPPORTED)],
)
def test_low_confidence_and_unsupported_go_to_a_person(
    ai: StubAI, reply: detail_module.extraction.CustomerTurn
) -> None:
    ai.turns = [reply]
    call = Call("C101").press("1").say()
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)
    assert ai.questions == []


# --- Questions -------------------------------------------------------------------------------


def test_answered_question_repeats_the_menu_or_the_details_question(ai: StubAI) -> None:
    question = turn(Intent.ASK_QUESTION, customer_question="How long is a visit?")
    ai.turns, ai.answers = [question, question], [answered(), answered()]
    call = Call("C101").say()
    assert call.awaiting == "menu"
    call.press("1").say()
    assert call.awaiting == "details"
    assert "one hour" in call.said and "a landmark near your home" in call.said
    # The question did not use up the one reminder.
    ai.turns = [turn(problem="noise")]
    assert call.say().awaiting == "details"


def test_question_during_an_offer_repeats_the_offer(ai: StubAI) -> None:
    call = offer_call(ai)
    ai.turns, ai.answers = [turn(Intent.ASK_QUESTION)], [answered()]
    call.say("How long will it take?")
    assert ai.questions == ["How long will it take?"]
    assert call.awaiting == "offer"
    assert call.state["offered_slots"] == [SLOT_14, SLOT_16]


def test_unknown_price_after_confirming_keeps_the_visit_confirmed(ai: StubAI) -> None:
    ai.turns = [turn(Intent.ASK_QUESTION, customer_question="Compressor price?")]
    ai.answers = [not_answered()]
    call = Call("C108").press("1").say()
    assert call.outcome() == ("confirmed", "human_handoff", SLOT_14)
    assert call.visit["needs_human"]
    assert "Compressor price?" in str(only_case()["next_action"])


def test_unknown_question_while_cancelling_is_held_for_a_person(ai: StubAI) -> None:
    ai.turns = [turn(Intent.CANCEL, customer_question="Is there a fee?")]
    ai.answers = [not_answered()]
    call = Call("C101").press("1").say()
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)
    assert "asked to cancel" in str(only_case()["next_action"])


# --- Keys and hang-ups -----------------------------------------------------------------------


def test_the_third_wrong_key_ends_the_call(ai: StubAI) -> None:
    call = Call("C101").press("7").press("9")
    assert call.awaiting == "menu"
    call.press("0")
    assert call.outcome() == ("pending_confirmation", "invalid_input", SLOT_09)
    assert count("call_responses", "NOT is_valid") == 3


def test_wrong_key_and_then_hang_up_is_invalid_input(ai: StubAI) -> None:
    call = Call("C101").press("7").hang_up()
    assert call.outcome() == ("pending_confirmation", "invalid_input", SLOT_09)


@pytest.mark.parametrize("ending", ["hang_up", "no_answer"])
def test_ending_the_call_at_the_menu(ai: StubAI, ending: str) -> None:
    call = Call("C101")
    getattr(call, ending)()
    assert call.outcome() == ("pending_confirmation", "no_answer", SLOT_09)


@pytest.mark.parametrize("ending", ["hang_up", "no_answer"])
@pytest.mark.parametrize("awaiting", ["details", "reschedule", "choice", "offer"])
def test_ending_the_call_later_always_has_an_outcome(
    ai: StubAI, awaiting: str, ending: str
) -> None:
    if awaiting == "details":
        call, expected = Call("C101").press("1"), ("confirmed", "human_handoff", SLOT_09)
    elif awaiting == "reschedule":
        call, expected = Call("C101").press("3"), ("under_review", "human_handoff", SLOT_09)
    elif awaiting == "choice":
        ai.turns = [turn(Intent.NOT_AVAILABLE)]
        call = Call("C101").press("1").say()
        expected = ("under_review", "human_handoff", SLOT_09)
    else:
        call, expected = offer_call(ai), ("under_review", "human_handoff", SLOT_11)
    getattr(call, ending)()
    assert call.outcome() == expected
    assert call.state["call_status"] == "hung_up"
    assert call.said == ""  # Nobody is listening any more.


def test_keys_in_the_middle_of_a_call(ai: StubAI) -> None:
    call = Call("C101").press("1").press("3")
    assert call.visit["status"] == "reschedule_requested"
    assert "which time" in call.said
    call.press("1")
    assert call.visit["status"] == "confirmed"
    call.press("8")
    assert "not a valid option" in call.said and "a landmark near your home" in call.said
    assert call.awaiting == "details"
    assert call.press("2").outcome() == ("cancelled", "cancelled", None)


def test_keys_during_an_offer(ai: StubAI) -> None:
    call = offer_call(ai).press("5")
    assert call.awaiting == "offer"
    assert call.state["offered_slots"] == [SLOT_14, SLOT_16]
    call.press("3")
    assert call.awaiting == "details"
    assert "which time you prefer" in call.said
    assert call.press("1").outcome() == ("confirmed", "scheduled", SLOT_11)


def test_a_key_after_a_withdrawn_confirmation(ai: StubAI) -> None:
    ai.turns = [turn(Intent.NOT_AVAILABLE, **FULL)]
    call = Call("C101").press("1").say()
    assert call.press("1").outcome() == ("confirmed", "scheduled", SLOT_09)


def test_a_long_call_goes_to_a_person(ai: StubAI) -> None:
    question = turn(Intent.ASK_QUESTION, customer_question="How long is a visit?")
    ai.turns, ai.answers = [question] * 8, [answered()] * 8
    call = Call("C101")
    for _ in range(8):
        call.say()
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)
    assert "8 replies" in str(only_case()["reason"])


# --- Customers without an open visit ---------------------------------------------------------


def test_blocked_customer_is_not_called(ai: StubAI) -> None:
    scheduling.mark_opted_out("C101")
    call = Call("C101")
    assert call.outcome() == ("pending_confirmation", "opted_out", SLOT_09)
    assert call.state["conversation_history"] == []
    assert call.state["call_status"] == "not_called"
    assert call.nodes == ["calling_agent", "persistence"]


def test_waiting_customer_without_a_visit(ai: StubAI) -> None:
    call = Call("C114")
    assert call.outcome() == (None, "waiting_list", None)
    assert "waiting list for 11 AM to 1 PM" in call.said


def test_customers_whose_visit_is_closed(ai: StubAI) -> None:
    visit_id = Call("C102", "first").press("2").visit["visit_id"]
    again = Call("C102", "second")
    assert again.outcome() == ("cancelled", "cancelled", None)
    assert again.visit["visit_id"] == visit_id

    Call("C104", "third").say("There is smoke")
    again = Call("C104", "fourth")
    assert again.outcome() == ("under_review", "human_handoff", SLOT_11)
    assert again.state["needs_human"]
    assert len(handoffs.list_handoffs()) == 1  # No second case for the same visit.

    ai.turns = [
        turn(Intent.RESCHEDULE, preferred_slot=SLOT_09, **FULL),
        turn(Intent.DECLINE_OFFER),
    ]
    Call("C107", "fifth").press("3").say().say()
    assert Call("C107", "sixth").outcome() == ("waiting_list", "waiting_list", None)


def test_customer_with_no_visit_at_all(ai: StubAI) -> None:
    run_sql("UPDATE waiting_list SET status = 'closed' WHERE customer_id = 'C114'")
    call = Call("C114")
    assert call.outcome() == (None, "human_handoff", None)
    assert only_case()["customer_name"] == "Pooja Trivedi"


# --- Refusals and failures -------------------------------------------------------------------


def test_visit_closed_by_someone_else_during_the_call(ai: StubAI) -> None:
    call = Call("C101").press("1")
    visit_id = call.visit["visit_id"]
    scheduling.cancel_visit(visit_id)
    ai.turns = [turn(**FULL)]
    call.say()
    assert call.outcome() == ("cancelled", "human_handoff", None)
    assert call.visit["needs_human"]
    assert "cancelled" in str(only_case()["reason"])
    assert "confirmed" not in call.said


@pytest.mark.parametrize("key", ["1", "2", "3"])
def test_visit_under_review_refuses_every_key(ai: StubAI, key: str) -> None:
    call = Call("C101")
    scheduling.hold_for_review(call.visit["visit_id"])
    call.press(key)
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)
    assert "waiting for a person" in str(only_case()["reason"])


@pytest.mark.parametrize("code", [code for code in ResultCode if code not in ("done", "unchanged")])
def test_no_refusal_is_reported_as_done(
    ai: StubAI, monkeypatch: pytest.MonkeyPatch, code: ResultCode
) -> None:
    results = [ScheduleResult(False, code, "Refused in a test.")]
    real = scheduling.cancel_visit

    def refuse_once(visit_id: int, **options: object) -> ScheduleResult:
        return results.pop() if results else real(visit_id)

    monkeypatch.setattr(scheduling, "cancel_visit", refuse_once)
    call = Call("C101").press("2")
    assert "cancelled" not in call.said
    if code in (ResultCode.SLOT_FULL, ResultCode.PLACE_AVAILABLE):
        return  # Impossible for a cancellation. It must only not be reported as done.
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)


def test_an_unexpected_result_is_not_reported_as_done(
    ai: StubAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    def pretend(visit_id: int, **_: object) -> ScheduleResult:
        return ScheduleResult(True, ResultCode.DONE, "Done?", visit_id, "confirmed")

    monkeypatch.setattr(scheduling, "cancel_visit", pretend)
    call = Call("C101").press("2")
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)


def test_extraction_failure_goes_to_a_person(ai: StubAI) -> None:
    ai.turns = [ExtractionError("Gemini took too long to answer.")]
    call = Call("C101").press("1").say("My fridge is broken")
    assert call.outcome() == ("under_review", "human_handoff", SLOT_09)
    assert "Gemini took too long" in str(only_case()["reason"])
    assert call.state["error"] == "Gemini took too long to answer."
    failed = [entry for entry in call.state["execution_logs"] if entry["status"] == "failed"]
    assert [entry["node"] for entry in failed] == ["detail_agent"]
    assert count("call_responses") == 2  # The reply itself was saved.


def test_rag_failure_goes_to_a_person(ai: StubAI) -> None:
    ai.turns = [turn(Intent.ASK_QUESTION, customer_question="Price?")]
    ai.answers = [RuntimeError("secret provider text")]
    call = Call("C101").press("1").say()
    assert call.outcome()[1] == "human_handoff"
    assert "secret" not in str(call.state)


def test_danger_is_escalated_even_if_a_node_cannot_save(
    ai: StubAI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The safety message needs no database, and the case is saved on the second try."""
    real, calls = handoff_module.save_case, []

    def fail_once(*args: object) -> object:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("password=hunter2")
        return real(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(handoff_module, "save_case", fail_once)
    monkeypatch.setattr(persistence_module, "save_case", fail_once)
    call = Call("C104").say("There is a burning smell")
    assert "switch off the power" in call.said
    assert call.outcome() == ("under_review", "human_handoff", SLOT_11)
    assert only_case()["priority"] == "urgent"
    assert "hunter2" not in str(call.state)


def test_failed_saving_is_shown_as_an_error(ai: StubAI, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> None:
        raise RuntimeError("password=hunter2")

    monkeypatch.setattr(persistence_module, "save_documents", fail)
    call = Call("C101").no_answer()
    assert call.finished
    assert call.state["error"] == "Unexpected problem (RuntimeError)."


@pytest.mark.usefixtures("mongo_down")
def test_mongodb_down_does_not_fail_the_call(ai: StubAI) -> None:
    call = Call("C104").say("There is a burning smell")
    assert call.outcome() == ("under_review", "human_handoff", SLOT_11)
    assert call.state["error"] is None
    assert "not reachable" in call.state["mongo_error"]
    assert "secret-host" not in str(call.state)
    assert only_case()["sync_pending"]
    log = handoffs.get_call_log("test-call")
    assert log is not None and log["decision"] == "human_handoff"


def test_everything_reaches_mongodb(ai: StubAI) -> None:
    ai.turns = [turn(problem="noise"), turn()]
    Call("C101").press("1").say().say()
    assert outbox.list_undelivered() == []
    transcript = mongo.get_document(MongoCollection.CALL_TRANSCRIPTS, "test-call")
    details = mongo.get_document(MongoCollection.EXTRACTED_DETAILS, "test-call")
    log = mongo.get_document(MongoCollection.AGENT_DECISION_LOGS, "test-call")
    case = mongo.get_document(MongoCollection.HUMAN_HANDOFF_CASES, "test-call")
    assert transcript and details and log and case
    assert transcript["transcript"][0]["speaker"] == "agent"
    assert transcript["transcript"] == log["transcript"]
    assert details["extracted_details"]["problem"] == "noise"
    assert log["call_status"] == "completed"
    assert log["execution_logs"][-1]["node"] == "persistence"
    assert log["handoff"]["reason"] == case["reason"]


# --- Running a node twice --------------------------------------------------------------------


def test_running_a_node_twice_changes_nothing_more(ai: StubAI) -> None:
    """LangGraph runs a node again if the app stopped before its result was saved."""
    call = Call("C101").press("1")
    state: CallState = call.state  # type: ignore[assignment]
    reply = {"type": "speech", "value": "It is noisy, near the temple"}
    state = apply(state, {"turn": 2, "customer_response": reply})

    def totals() -> list[int]:
        tables = ("call_responses", "mongo_outbox", "technician_schedule", "visits")
        return [count(table) for table in tables]

    ai.turns = [turn(**FULL), turn(**FULL)]
    first = detail_agent(state)
    before = totals()
    second = detail_agent(state)
    assert totals() == before
    assert {**first, "extracted_information": None} == {**second, "extracted_information": None}

    for name, slot, status in (
        ("reschedule", "evening", "rescheduled"),
        ("cancel", None, "cancelled"),
    ):
        action = {"name": name, "slot": slot, "reason": "Test."}
        ready = apply(state, {"action": action})
        done = scheduling_tool(ready)
        before = totals()
        assert scheduling_tool(ready)["visit_status"] == done["visit_status"] == status
        assert totals() == before


def test_handoff_and_persistence_twice_make_one_case(ai: StubAI) -> None:
    call = Call("C101").press("1")
    request = {
        "reason": "Test.", "next_action": "Call.", "priority": "normal",
        "keep_confirmed": False, "opt_out": False,
    }  # fmt: skip
    state = apply(call.state, {"handoff": request})  # type: ignore[arg-type]
    human_handoff(state)
    state = apply(state, human_handoff(state))
    persistence(state)
    persistence(state)
    assert only_case()["reason"] == "Test."
    assert count("mongo_outbox") == 3  # Transcript, decision log and case. No details were given.


# --- Language, logs and structure ------------------------------------------------------------


def test_the_agent_switches_to_hindi(ai: StubAI) -> None:
    call = Call("C105").press("7").press("1")
    assert "Please tell me" in call.said
    ai.turns = [turn(problem="cooling_issue", language="Hindi"), turn(landmark="temple")]
    call.say("एसी ठंडा नहीं कर रहा")
    assert "कृपया बताएँ" in call.said
    call.say("Mandir")  # A short word does not switch back to English.
    assert "धन्यवाद" in call.said
    assert call.outcome() == ("confirmed", "scheduled", SLOT_14)


def test_safety_message_in_hindi(ai: StubAI) -> None:
    call = Call("C104").say("वॉशिंग मशीन से जलने की बदबू आ रही है")
    assert "मेन स्विच" in call.said


def test_every_node_writes_a_complete_log_entry(ai: StubAI) -> None:
    ai.turns = [turn(**FULL)]
    logs = Call("C101").press("1").say().state["execution_logs"]
    for entry in logs:
        assert set(entry) == {
            "node", "status", "started_at", "duration_ms",
            "input", "output", "state_change", "error",
        }  # fmt: skip
        assert entry["status"] == "done"
    changed = [entry["state_change"].get("visit_status") for entry in logs]
    assert {"from": "pending_confirmation", "to": "confirmed"} in changed


def test_diagram_shows_all_nodes() -> None:
    diagram = mermaid_text()
    for name in (
        "calling_agent", "wait_for_customer", "detail_agent", "decision_agent",
        "rag_tool", "scheduling_tool", "human_handoff", "persistence",
    ):  # fmt: skip
        assert name in diagram
