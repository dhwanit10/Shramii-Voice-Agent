"""Phase 2: scheduling operations, the waiting list, parallel changes and read-only queries."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier
from typing import Any

import pytest
from sqlalchemy import text

from app.config import PROJECT_ROOT
from app.db import postgres, seed
from app.schemas import CustomerInput, Decision, InputType, RepairDetails, Slot, VisitStatus
from app.services import queries, scheduling
from app.services.scheduling import ResultCode, ReviewAction, ScheduleResult

FIRST_BOARD = {
    "09:00-11:00": ["C101", "C102", "C103"],
    "11:00-13:00": ["C104", "C106", "C107"],
    "14:00-16:00": ["C105", "C108", None],
    "16:00-18:00": ["C109", "C110", None],
}


@pytest.fixture(autouse=True)
def fresh_postgres(test_databases: None) -> None:
    """Restore the demo data in PostgreSQL only. These tests never write to MongoDB."""
    with postgres.transaction() as connection:
        assert connection.scalar(text("SELECT current_database()")) == "shramii_test"
        seed._truncate_tables(connection)
        seed._insert_demo_data(connection)


def run_sql(query: str, **values: Any) -> Any:
    """Run one statement and return the first value, if there is one."""
    with postgres.transaction() as connection:
        result = connection.execute(text(query), values)
        return result.scalar() if result.returns_rows else None


def customer(customer_id: str) -> dict[str, Any]:
    row = queries.get_customer_visit(customer_id)
    assert row is not None
    return row


def visit_of(customer_id: str) -> int:
    return customer(customer_id)["visit_id"]


def status_of(customer_id: str) -> tuple[str, str | None]:
    row = customer(customer_id)
    return row["status"], row["slot"]


def board() -> dict[str, list[str | None]]:
    """Customers per slot, in technician order."""
    technicians = queries.schedule_board()
    return {
        slot.value: [(row["slots"][slot.value] or {}).get("customer_id") for row in technicians]
        for slot in Slot
    }


def waiting() -> list[str]:
    return [row["customer_id"] for row in queries.waiting_list_rows()]


def filled(result: ScheduleResult) -> list[tuple[str, str]]:
    return [(place.customer_id, place.slot) for place in result.filled]


def clear_waiting_list() -> None:
    run_sql("UPDATE waiting_list SET status = 'closed'")


def run_together(*actions: Callable[[], ScheduleResult]) -> list[ScheduleResult]:
    """Start all actions at the same moment, each in its own thread and transaction."""
    barrier = Barrier(len(actions))

    def start(action: Callable[[], ScheduleResult]) -> ScheduleResult:
        barrier.wait(timeout=10)
        return action()

    with ThreadPoolExecutor(len(actions)) as pool:
        return list(pool.map(start, actions, timeout=30))


# --- Confirm, withdraw and request another time ---


def test_confirm_withdraw_and_confirm_again() -> None:
    visit_id = visit_of("C101")
    result = scheduling.confirm_visit(visit_id)
    assert (result.ok, result.code, result.status) == (True, ResultCode.DONE, "confirmed")
    assert (result.technician_id, result.slot) == ("T1", "09:00-11:00")
    assert scheduling.confirm_visit(visit_id).code == ResultCode.UNCHANGED

    assert scheduling.withdraw_confirmation(visit_id).code == ResultCode.DONE
    assert status_of("C101") == ("pending_confirmation", "09:00-11:00")
    assert scheduling.withdraw_confirmation(visit_id).code == ResultCode.UNCHANGED
    assert scheduling.confirm_visit(visit_id).code == ResultCode.DONE


def test_request_reschedule_keeps_the_place() -> None:
    visit_id = visit_of("C101")
    assert scheduling.request_reschedule(visit_id).code == ResultCode.DONE
    assert status_of("C101") == ("reschedule_requested", "09:00-11:00")
    assert scheduling.request_reschedule(visit_id).code == ResultCode.UNCHANGED
    assert board() == FIRST_BOARD


OPERATIONS: dict[str, Callable[[int], ScheduleResult]] = {
    "confirm": scheduling.confirm_visit,
    "withdraw": scheduling.withdraw_confirmation,
    "request": scheduling.request_reschedule,
    "cancel": scheduling.cancel_visit,
    "reschedule": lambda visit_id: scheduling.reschedule_visit(visit_id, "any"),
    "wait": lambda visit_id: scheduling.add_to_waiting_list(visit_id, Slot.SLOT_09),
    "hold": scheduling.hold_for_review,
    "flag": scheduling.flag_for_human,
    "outcome": lambda visit_id: scheduling.set_last_call_outcome(visit_id, Decision.NO_ANSWER),
    "resolve": lambda visit_id: scheduling.resolve_review(visit_id, ReviewAction.CONFIRM),
}


@pytest.mark.parametrize("name", OPERATIONS)
def test_unknown_visit_is_refused(name: str) -> None:
    result = OPERATIONS[name](9999)
    assert (result.ok, result.code) == (False, ResultCode.NOT_FOUND)


def test_a_cancelled_visit_cannot_be_changed() -> None:
    visit_id = visit_of("C105")
    scheduling.cancel_visit(visit_id)
    for name in ("confirm", "withdraw", "request", "reschedule", "wait", "hold", "resolve"):
        result = OPERATIONS[name](visit_id)
        assert (result.ok, result.code) == (False, ResultCode.VISIT_CANCELLED), name
    assert status_of("C105") == ("cancelled", None)


def test_only_a_person_can_change_a_visit_under_review() -> None:
    visit_id = visit_of("C104")
    assert scheduling.hold_for_review(visit_id).code == ResultCode.DONE
    assert scheduling.hold_for_review(visit_id).code == ResultCode.UNCHANGED
    for name in ("confirm", "withdraw", "request", "cancel", "reschedule", "wait"):
        result = OPERATIONS[name](visit_id)
        assert (result.ok, result.code) == (False, ResultCode.UNDER_REVIEW), name
    assert status_of("C104") == ("under_review", "11:00-13:00")
    assert customer("C104")["needs_human"] is True


# --- Cancel and fill the freed place ---


def test_cancel_gives_the_place_to_the_longest_waiting_customer() -> None:
    result = scheduling.cancel_visit(visit_of("C102"))
    assert (result.ok, result.status, result.slot) == (True, "cancelled", None)
    assert filled(result) == [("C111", "09:00-11:00")]
    assert result.filled[0].technician_id == "T2"
    assert status_of("C111") == ("pending_confirmation", "09:00-11:00")
    assert board()["09:00-11:00"] == ["C101", "C111", "C103"]
    assert waiting() == ["C112", "C113", "C114"]


def test_cancelling_twice_fills_only_once() -> None:
    visit_id = visit_of("C102")
    scheduling.cancel_visit(visit_id)
    again = scheduling.cancel_visit(visit_id)
    assert (again.ok, again.code, again.filled) == (True, ResultCode.UNCHANGED, [])
    assert waiting() == ["C112", "C113", "C114"]


def test_cancel_leaves_the_place_free_when_nobody_wants_it() -> None:
    assert scheduling.cancel_visit(visit_of("C109")).filled == []
    assert board()["16:00-18:00"] == [None, "C110", None]
    assert waiting() == ["C111", "C112", "C113", "C114"]


def test_cancel_closes_the_customers_own_waiting_entry() -> None:
    # C101 has a place at 09:00 and is also first in line for 09:00.
    run_sql("""
        INSERT INTO waiting_list
            (customer_id, visit_id, service_date, appliance, preferred_slot, waiting_since)
        SELECT customer_id, visit_id, service_date, appliance, '09:00-11:00', now() - interval '9 h'
        FROM visits WHERE customer_id = 'C101'
    """)
    assert filled(scheduling.cancel_visit(visit_of("C101"))) == [("C111", "09:00-11:00")]
    assert "C101" not in waiting()


def test_opted_out_and_reviewed_customers_are_skipped() -> None:
    assert scheduling.mark_opted_out("C111").ok
    assert filled(scheduling.cancel_visit(visit_of("C102"))) == [("C113", "09:00-11:00")]
    assert waiting() == ["C111", "C112", "C114"]

    # C106 waits for 11:00 longer than anyone, but a person is reviewing the visit.
    scheduling.add_to_waiting_list(visit_of("C106"), Slot.SLOT_11)
    run_sql("UPDATE waiting_list SET waiting_since = '2000-01-01' WHERE customer_id = 'C106'")
    scheduling.hold_for_review(visit_of("C106"))
    assert filled(scheduling.cancel_visit(visit_of("C107"))) == [("C114", "11:00-13:00")]
    assert status_of("C106") == ("under_review", None)


def test_waiting_entries_for_another_date_are_ignored() -> None:
    run_sql("UPDATE waiting_list SET service_date = service_date + 1 WHERE customer_id = 'C111'")
    assert filled(scheduling.cancel_visit(visit_of("C102"))) == [("C113", "09:00-11:00")]


@pytest.mark.parametrize("linked", [True, False])
def test_filling_reuses_an_existing_visit_and_fills_its_old_place(linked: bool) -> None:
    # C109 holds 16:00 but has waited longest for 09:00. C105 at 14:00 waits for the evening.
    for customer_id, slot in (("C109", "morning"), ("C105", "evening")):
        run_sql(
            """
            INSERT INTO waiting_list
                (customer_id, visit_id, service_date, appliance, preferred_slot, waiting_since)
            SELECT customer_id, CASE WHEN :linked THEN visit_id END, service_date, appliance,
                   :slot, now() - interval '9 hours'
            FROM visits WHERE customer_id = :customer_id
            """,
            customer_id=customer_id,
            slot=slot,
            linked=linked,
        )
    old_visit = visit_of("C109")
    result = scheduling.cancel_visit(visit_of("C102"))
    assert filled(result) == [("C109", "09:00-11:00"), ("C105", "16:00-18:00")]
    assert visit_of("C109") == old_visit
    assert run_sql("SELECT count(*) FROM visits WHERE customer_id IN ('C105', 'C109')") == 2
    assert board() == {
        "09:00-11:00": ["C101", "C109", "C103"],
        "11:00-13:00": ["C104", "C106", "C107"],
        "14:00-16:00": [None, "C108", None],
        "16:00-18:00": ["C105", "C110", None],
    }


# --- Reschedule ---


def test_reschedule_moves_the_visit_and_fills_the_old_place() -> None:
    result = scheduling.reschedule_visit(visit_of("C103"), "afternoon")
    assert (result.code, result.status) == (ResultCode.DONE, "rescheduled")
    assert (result.technician_id, result.slot) == ("T3", "14:00-16:00")
    assert filled(result) == [("C111", "09:00-11:00")]

    again = scheduling.reschedule_visit(visit_of("C103"), "afternoon")
    assert (again.ok, again.code, again.filled) == (True, ResultCode.UNCHANGED, [])
    assert scheduling.confirm_visit(visit_of("C103")).status == "rescheduled"


def test_full_slot_keeps_the_old_place() -> None:
    before = run_sql("SELECT schedule_id FROM technician_schedule WHERE visit_id = 7")
    result = scheduling.reschedule_visit(7, Slot.SLOT_09)
    assert (result.ok, result.code) == (False, ResultCode.SLOT_FULL)
    assert (result.status, result.slot) == ("pending_confirmation", "11:00-13:00")
    assert board() == FIRST_BOARD
    assert waiting() == ["C111", "C112", "C113", "C114"]
    # The same row is still active, so the savepoint undid the release.
    row = run_sql(
        "SELECT schedule_id FROM technician_schedule WHERE visit_id = 7 AND status = 'active'"
    )
    assert row == before
    assert run_sql("SELECT count(*) FROM technician_schedule WHERE status = 'released'") == 0


def test_a_fitting_slot_word_keeps_the_current_place() -> None:
    result = scheduling.reschedule_visit(visit_of("C109"), "afternoon")
    assert (result.code, result.status, result.slot) == (
        ResultCode.DONE,
        "confirmed",
        "16:00-18:00",
    )
    assert board() == FIRST_BOARD


@pytest.mark.parametrize("slot", ["after_lunch", "maybe", ""])
def test_unclear_slots_are_never_accepted(slot: str) -> None:
    visit_id = visit_of("C109")
    for result in (
        scheduling.reschedule_visit(visit_id, slot),
        scheduling.add_to_waiting_list(visit_id, slot),
        scheduling.resolve_review(visit_id, ReviewAction.RESCHEDULE, slot),
    ):
        assert (result.ok, result.code) == (False, ResultCode.INVALID_SLOT)
    assert status_of("C109") == ("pending_confirmation", "16:00-18:00")


def test_slot_words_are_tried_in_order() -> None:
    assert scheduling.slots_for("morning") == [Slot.SLOT_09, Slot.SLOT_11]
    assert scheduling.slots_for("afternoon") == [Slot.SLOT_14, Slot.SLOT_16]
    assert scheduling.slots_for("evening") == [Slot.SLOT_16]
    assert scheduling.slots_for("any") == list(Slot)
    # 14:00 is taken first. When it is full, the next customer gets 16:00.
    first = scheduling.reschedule_visit(visit_of("C101"), "afternoon")
    second = scheduling.reschedule_visit(visit_of("C104"), "afternoon")
    assert (first.slot, second.slot) == ("14:00-16:00", "16:00-18:00")


def test_free_slots_ignore_technicians_who_are_not_active() -> None:
    day = seed.tomorrow()
    assert scheduling.free_slots(day) == [Slot.SLOT_14, Slot.SLOT_16]
    assert scheduling.free_slots(day + timedelta(days=1)) == list(Slot)
    run_sql("UPDATE technicians SET is_active = false WHERE technician_id = 'T3'")
    assert scheduling.free_slots(day) == []
    assert scheduling.reschedule_visit(1, "afternoon").code == ResultCode.SLOT_FULL


# --- Join the waiting list ---


def test_joining_the_waiting_list_releases_and_fills_the_place() -> None:
    visit_id = visit_of("C107")
    result = scheduling.add_to_waiting_list(visit_id, Slot.SLOT_09)
    assert (result.ok, result.status, result.slot) == (True, "waiting_list", None)
    assert filled(result) == [("C112", "11:00-13:00")]
    assert waiting() == ["C111", "C113", "C114", "C107"]
    assert queries.waiting_list_rows()[-1]["visit_id"] == visit_id

    again = scheduling.add_to_waiting_list(visit_id, Slot.SLOT_09)
    assert (again.code, again.filled) == (ResultCode.UNCHANGED, [])
    assert scheduling.confirm_visit(visit_id).code == ResultCode.NO_PLACE
    assert scheduling.request_reschedule(visit_id).status == "waiting_list"


def test_a_released_place_is_never_given_back_to_the_same_customer() -> None:
    clear_waiting_list()
    result = scheduling.add_to_waiting_list(visit_of("C107"), "morning")
    assert (result.status, result.filled) == ("waiting_list", [])
    assert board()["11:00-13:00"] == ["C104", "C106", None]
    assert waiting() == ["C107"]


def test_joining_can_free_the_wanted_slot_for_the_same_customer() -> None:
    # C101 at 09:00 waits for 11:00, so when C107 leaves 11:00 the two swap places.
    clear_waiting_list()
    scheduling.add_to_waiting_list(visit_of("C101"), Slot.SLOT_11)
    run_sql("""
        INSERT INTO technician_schedule (technician_id, visit_id, service_date, slot)
        SELECT 'T1', visit_id, service_date, '09:00-11:00' FROM visits WHERE customer_id = 'C101'
    """)
    result = scheduling.add_to_waiting_list(visit_of("C107"), Slot.SLOT_09)
    assert filled(result) == [("C101", "11:00-13:00"), ("C107", "09:00-11:00")]
    assert (result.status, result.slot) == ("pending_confirmation", "09:00-11:00")
    assert waiting() == []


def test_waiting_for_a_slot_with_a_free_place_is_refused() -> None:
    result = scheduling.add_to_waiting_list(visit_of("C107"), "evening")
    assert (result.ok, result.code) == (False, ResultCode.PLACE_AVAILABLE)
    assert (result.status, result.slot) == ("pending_confirmation", "11:00-13:00")


def test_a_waiting_customer_can_change_slot_or_take_a_free_place() -> None:
    visit_id = visit_of("C107")
    scheduling.add_to_waiting_list(visit_id, Slot.SLOT_09)
    assert scheduling.add_to_waiting_list(visit_id, Slot.SLOT_11).code == ResultCode.DONE
    assert customer("C107")["waiting_for"] == "11:00-13:00"

    result = scheduling.reschedule_visit(visit_id, "evening")
    assert (result.status, result.slot) == ("rescheduled", "16:00-18:00")
    assert "C107" not in waiting()


# --- Human review ---


def test_flag_for_human_keeps_the_status() -> None:
    visit_id = visit_of("C108")
    scheduling.confirm_visit(visit_id)
    assert scheduling.flag_for_human(visit_id).status == "confirmed"
    assert scheduling.flag_for_human(visit_id).code == ResultCode.UNCHANGED
    assert customer("C108")["needs_human"] is True
    assert scheduling.resolve_review(visit_id, ReviewAction.CONFIRM).ok
    assert customer("C108")["needs_human"] is False


@pytest.mark.parametrize(
    ("action", "slot", "expected"),
    [
        (ReviewAction.CONFIRM, None, ("confirmed", "11:00-13:00")),
        (ReviewAction.CANCEL, None, ("cancelled", None)),
        (ReviewAction.RESCHEDULE, Slot.SLOT_16, ("rescheduled", "16:00-18:00")),
        (ReviewAction.RESCHEDULE, Slot.SLOT_11, ("confirmed", "11:00-13:00")),
    ],
)
def test_resolve_review(
    action: ReviewAction, slot: str | None, expected: tuple[str, str | None]
) -> None:
    visit_id = visit_of("C104")
    scheduling.hold_for_review(visit_id)
    assert scheduling.resolve_review(visit_id, action, slot).ok
    assert status_of("C104") == expected
    assert customer("C104")["needs_human"] is False
    again = scheduling.resolve_review(visit_id, action, slot)
    assert (again.ok, again.code) == (True, ResultCode.UNCHANGED)


def test_a_failed_resolution_still_needs_a_human() -> None:
    visit_id = visit_of("C104")
    scheduling.hold_for_review(visit_id)
    result = scheduling.resolve_review(visit_id, ReviewAction.RESCHEDULE, Slot.SLOT_09)
    assert (result.ok, result.code) == (False, ResultCode.SLOT_FULL)
    assert status_of("C104") == ("under_review", "11:00-13:00")
    assert customer("C104")["needs_human"] is True


# --- Details, opt-out and call records ---


def test_repair_details_never_erase_saved_values() -> None:
    visit_id = visit_of("C101")
    details = RepairDetails(
        appliance=None,
        problem="cooling_issue",
        landmark="railway station",
        preferred_slot=None,
        language="Hindi",
        is_clear=True,
        is_urgent=False,
        needs_human=False,
        reason=None,
    )
    assert scheduling.save_repair_details(visit_id, details).ok
    later = details.model_copy(update={"problem": None, "preferred_slot": "morning"})
    assert scheduling.save_repair_details(visit_id, later).ok
    row = customer("C101")
    assert (row["appliance"], row["problem"], row["landmark"], row["preferred_slot"]) == (
        "refrigerator",
        "cooling_issue",
        "railway station",
        "morning",
    )
    assert scheduling.save_repair_details(9999, details).code == ResultCode.NOT_FOUND
    scheduling.cancel_visit(visit_id)
    assert scheduling.save_repair_details(visit_id, details).code == ResultCode.VISIT_CANCELLED


def test_opt_out_blocks_calls_but_keeps_the_place() -> None:
    assert scheduling.is_blocked("C110") is False
    assert scheduling.mark_opted_out("C110").ok
    assert scheduling.mark_opted_out("C110").ok
    assert scheduling.is_blocked("C110") is True
    assert customer("C110")["do_not_call"] is True
    assert status_of("C110") == ("pending_confirmation", "16:00-18:00")
    assert scheduling.mark_opted_out("C999").code == ResultCode.NOT_FOUND


def test_call_records_are_saved_once() -> None:
    wrong_key = CustomerInput(type=InputType.DTMF, value="7")

    def save(turn: int) -> bool:
        return scheduling.record_call_response(
            "call-1", turn, "C105", wrong_key, visit_id=visit_of("C105"), is_valid=False
        )

    assert [save(1), save(1), save(2)] == [True, False, True]
    assert run_sql("SELECT count(*) FROM call_responses WHERE NOT is_valid") == 2

    assert scheduling.set_last_call_outcome(visit_of("C105"), Decision.INVALID_INPUT).ok
    assert customer("C105")["last_call_outcome"] == "invalid_input"
    assert status_of("C105") == ("pending_confirmation", "14:00-16:00")


def test_operations_join_the_callers_transaction() -> None:
    visit_id = visit_of("C102")
    with pytest.raises(RuntimeError), postgres.transaction() as connection:
        assert scheduling.cancel_visit(visit_id, connection=connection).ok
        inside = queries.get_customer_visit("C102", connection=connection)
        assert inside is not None and inside["status"] == "cancelled"
        raise RuntimeError("saving a document failed")
    assert board() == FIRST_BOARD
    assert waiting() == ["C111", "C112", "C113", "C114"]


# --- Changes at the same time ---


def test_two_simultaneous_cancellations_fill_different_customers() -> None:
    first, second = visit_of("C101"), visit_of("C102")
    results = run_together(
        lambda: scheduling.cancel_visit(first), lambda: scheduling.cancel_visit(second)
    )
    assert all(result.ok for result in results)
    assert sorted(filled(results[0]) + filled(results[1])) == [
        ("C111", "09:00-11:00"),
        ("C113", "09:00-11:00"),
    ]
    assert sorted(str(name) for name in board()["09:00-11:00"]) == ["C103", "C111", "C113"]
    assert waiting() == ["C112", "C114"]


def test_a_second_cancellation_waits_for_the_first_to_commit() -> None:
    """The same rule as above with a fixed order, so it fails every time if the lock is missing."""
    first, second = visit_of("C101"), visit_of("C102")
    with ThreadPoolExecutor(1) as pool:
        with postgres.transaction() as connection:
            result = scheduling.cancel_visit(first, connection=connection)
            assert filled(result) == [("C111", "09:00-11:00")]
            later = pool.submit(scheduling.cancel_visit, second)
            with pytest.raises(TimeoutError):
                later.result(timeout=0.3)
        assert filled(later.result(timeout=10)) == [("C113", "09:00-11:00")]


def test_the_same_cancellation_twice_at_once_fills_once() -> None:
    visit_id = visit_of("C102")
    results = run_together(*[lambda: scheduling.cancel_visit(visit_id)] * 2)
    assert sorted(result.code for result in results) == [ResultCode.DONE, ResultCode.UNCHANGED]
    assert waiting() == ["C112", "C113", "C114"]


def test_two_customers_swap_slots_at_once() -> None:
    at_14, at_16 = visit_of("C105"), visit_of("C109")
    results = run_together(
        lambda: scheduling.reschedule_visit(at_14, Slot.SLOT_16),
        lambda: scheduling.reschedule_visit(at_16, Slot.SLOT_14),
    )
    assert [(r.code, r.slot) for r in results] == [
        (ResultCode.DONE, "16:00-18:00"),
        (ResultCode.DONE, "14:00-16:00"),
    ]


def test_swapping_between_full_slots_is_refused_and_loses_nothing() -> None:
    at_09, at_11 = visit_of("C101"), visit_of("C104")
    results = run_together(
        lambda: scheduling.reschedule_visit(at_09, Slot.SLOT_11),
        lambda: scheduling.reschedule_visit(at_11, Slot.SLOT_09),
    )
    assert [result.code for result in results] == [ResultCode.SLOT_FULL] * 2
    assert board() == FIRST_BOARD


@pytest.mark.parametrize("use_date_lock", [True, False])
def test_ten_customers_compete_for_one_free_place(
    use_date_lock: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if not use_date_lock:
        # Without the advisory lock, the unique index alone must still stop a double booking.
        monkeypatch.setattr(scheduling, "_lock_date", lambda db, service_date: None)
    clear_waiting_list()
    # Only one place at 16:00 is free. Eight visits are in other slots, so add two more visits.
    run_sql(
        """
        INSERT INTO visits (customer_id, service_date, appliance)
        VALUES ('C111', :day, 'refrigerator'), ('C112', :day, 'microwave')
        """,
        day=seed.tomorrow(),
    )
    competitors = [*(f"C{number}" for number in range(101, 109)), "C111", "C112"]
    visits = [visit_of(customer_id) for customer_id in competitors]
    before = {customer_id: status_of(customer_id) for customer_id in competitors}

    def attempt(visit_id: int) -> Callable[[], ScheduleResult]:
        return lambda: scheduling.reschedule_visit(visit_id, Slot.SLOT_16)

    results = run_together(*(attempt(visit_id) for visit_id in visits))
    codes = [result.code for result in results]
    assert codes.count(ResultCode.DONE) == 1
    assert codes.count(ResultCode.SLOT_FULL) == 9

    winner = competitors[codes.index(ResultCode.DONE)]
    assert board()["16:00-18:00"] == ["C109", "C110", winner]
    for customer_id in competitors:
        if customer_id != winner:
            assert status_of(customer_id) == before[customer_id]


# --- The whole demo batch, without AI ---


def play_batch() -> None:
    """Apply the plan's ten calls in order. This is what the call graph will do in Phase 4."""

    def ending(customer_id: str, outcome: Decision) -> None:
        scheduling.set_last_call_outcome(visit_of(customer_id), outcome)

    assert scheduling.confirm_visit(visit_of("C101")).ok
    ending("C101", Decision.SCHEDULED)
    assert filled(scheduling.cancel_visit(visit_of("C102"))) == [("C111", "09:00-11:00")]
    ending("C102", Decision.CANCELLED)
    assert filled(scheduling.reschedule_visit(visit_of("C103"), "afternoon")) == [
        ("C113", "09:00-11:00")
    ]
    ending("C103", Decision.SCHEDULED)
    assert scheduling.hold_for_review(visit_of("C104")).ok
    ending("C104", Decision.HUMAN_HANDOFF)
    assert scheduling.confirm_visit(visit_of("C105")).ok
    ending("C105", Decision.SCHEDULED)
    ending("C106", Decision.NO_ANSWER)

    full = scheduling.reschedule_visit(visit_of("C107"), Slot.SLOT_09)
    assert (full.code, full.slot) == (ResultCode.SLOT_FULL, "11:00-13:00")
    assert scheduling.free_slots(seed.tomorrow()) == [Slot.SLOT_16]
    assert filled(scheduling.reschedule_visit(visit_of("C107"), Slot.SLOT_16)) == [
        ("C112", "11:00-13:00")
    ]
    ending("C107", Decision.SCHEDULED)

    assert scheduling.confirm_visit(visit_of("C108")).ok
    assert scheduling.flag_for_human(visit_of("C108")).ok
    ending("C108", Decision.HUMAN_HANDOFF)
    assert scheduling.hold_for_review(visit_of("C109")).ok
    ending("C109", Decision.HUMAN_HANDOFF)
    assert scheduling.mark_opted_out("C110").ok
    ending("C110", Decision.OPTED_OUT)


def test_batch_gives_the_exact_final_board() -> None:
    play_batch()
    assert board() == {
        "09:00-11:00": ["C101", "C111", "C113"],
        "11:00-13:00": ["C104", "C106", "C112"],
        "14:00-16:00": ["C105", "C108", "C103"],
        "16:00-18:00": ["C109", "C110", "C107"],
    }
    assert waiting() == ["C114"]
    rows = queries.schedule_rows()
    assert len(rows) == 12
    assert {row["customer_id"]: row["status"] for row in rows} == {
        "C101": "confirmed",
        "C103": "rescheduled",
        "C104": "under_review",
        "C105": "confirmed",
        "C106": "pending_confirmation",
        "C107": "rescheduled",
        "C108": "confirmed",
        "C109": "under_review",
        "C110": "pending_confirmation",
        "C111": "pending_confirmation",
        "C112": "pending_confirmation",
        "C113": "pending_confirmation",
    }
    assert status_of("C102") == ("cancelled", None)
    people = [row["customer_id"] for row in queries.list_customers() if row["needs_human"]]
    assert people == ["C104", "C108", "C109"]

    metrics = queries.dashboard_metrics()
    assert metrics["total_visits"] == 13
    assert (metrics["confirmed"], metrics["cancelled"], metrics["rescheduled"]) == (3, 1, 2)
    assert (metrics["no_answer"], metrics["waiting_list_customers"]) == (1, 1)
    assert metrics["technicians_available"] == 0
    assert metrics["call_outcomes"] == {
        "scheduled": 4,
        "cancelled": 1,
        "reschedule_requested": 0,
        "waiting_list": 0,
        "human_handoff": 3,
        "no_answer": 1,
        "invalid_input": 0,
        "opted_out": 1,
    }
    assert [(row["technician_id"], row["booked"], row["free"]) for row in metrics["workload"]] == [
        ("T1", 4, 0),
        ("T2", 4, 0),
        ("T3", 4, 0),
    ]


# --- Queries ---


def test_first_board_and_metrics() -> None:
    assert board() == FIRST_BOARD
    metrics = queries.dashboard_metrics()
    assert metrics["service_date"] == seed.tomorrow()
    assert (metrics["total_visits"], metrics["waiting_list_customers"]) == (10, 4)
    assert (metrics["human_cases"], metrics["technicians_available"]) == (0, 1)


def test_schedule_filters() -> None:
    scheduling.confirm_visit(visit_of("C101"))
    assert len(queries.schedule_rows()) == 10
    assert [row["customer_id"] for row in queries.schedule_rows("T3")] == ["C103", "C107"]
    confirmed = queries.schedule_rows(status=VisitStatus.CONFIRMED)
    assert [row["customer_id"] for row in confirmed] == ["C101"]
    assert queries.schedule_rows("T2", VisitStatus.CONFIRMED) == []


def test_customers_without_a_visit_are_listed() -> None:
    customers = queries.list_customers()
    assert [row["customer_id"] for row in customers] == [f"C{number}" for number in range(101, 115)]
    assert customers[-1]["visit_id"] is None
    assert customers[-1]["waiting_for"] == "11:00-13:00"
    assert customers[0] == queries.get_customer_visit("C101")
    assert queries.get_customer_visit("C999") is None


def test_out_of_date_data_is_reported_and_still_shown() -> None:
    assert queries.service_date_status()["is_out_of_date"] is False
    for table in ("visits", "technician_schedule", "waiting_list"):
        run_sql(f"UPDATE {table} SET service_date = service_date - 3")
    status = queries.service_date_status()
    assert status["is_out_of_date"] is True
    assert isinstance(status["service_date"], date)
    assert status["expected_date"] == seed.tomorrow()
    assert len(queries.schedule_rows()) == 10


def test_the_schedule_file_still_runs_on_its_own() -> None:
    query = (PROJECT_ROOT / "sql" / "tomorrow_schedule.sql").read_text(encoding="utf-8")
    with postgres.transaction() as connection:
        rows = [dict(row) for row in connection.exec_driver_sql(query).mappings()]
    assert rows == queries.schedule_rows()
