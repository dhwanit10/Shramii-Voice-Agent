"""Scheduling rules. Python decides, and PostgreSQL enforces that no place is booked twice.

Sharing a transaction: every function takes an optional `connection`. Without it, the function
opens and commits its own transaction. With it, the function joins the caller's transaction and
the caller commits, so documents can be saved together with the booking change:

    with postgres.transaction() as connection:
        result = cancel_visit(visit_id, connection=connection)
        outbox.save_document(connection, ...)

In a shared transaction, change the visit first and save documents after it. Every caller then
takes locks in the same order, which prevents deadlocks.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from sqlalchemy import Connection, text

from app.db.postgres import transaction
from app.schemas import CustomerInput, Decision, RepairDetails, Slot, VisitStatus

# The slots each word stands for, in the order they are tried. "after_lunch" is missing on purpose:
# it is ambiguous, so it is never accepted.
SLOT_WORDS: dict[str, list[Slot]] = {
    "morning": [Slot.SLOT_09, Slot.SLOT_11],
    "afternoon": [Slot.SLOT_14, Slot.SLOT_16],
    "evening": [Slot.SLOT_16],
    "any": list(Slot),
}

# The customer has agreed to the booked time.
AGREED = (VisitStatus.CONFIRMED, VisitStatus.RESCHEDULED)

# First half of the advisory lock key, so other programs' locks cannot clash with ours.
LOCK_NAMESPACE = 7401
MAX_FILLS = 20  # Safety limit. Each fill uses up one waiting-list entry, so it always ends.


class ResultCode(StrEnum):
    DONE = "done"
    UNCHANGED = "unchanged"  # Already in the requested state, for example after a retry
    # Refusals. Nothing was changed.
    SLOT_FULL = "slot_full"
    PLACE_AVAILABLE = "place_available"  # No need to wait: the wanted slot has a free place
    INVALID_SLOT = "invalid_slot"
    NOT_FOUND = "not_found"
    VISIT_CANCELLED = "visit_cancelled"
    UNDER_REVIEW = "under_review"  # Only resolve_review may change this visit
    NO_PLACE = "no_place"  # The visit has no booked place
    ALREADY_RESOLVED = "already_resolved"  # Used by handoffs.py


class ReviewAction(StrEnum):
    CONFIRM = "confirm"
    CANCEL = "cancel"
    RESCHEDULE = "reschedule"


@dataclass(frozen=True)
class FilledPlace:
    """A waiting customer who was given a freed place."""

    customer_id: str
    customer_name: str
    visit_id: int
    technician_id: str
    technician: str
    slot: str


@dataclass(frozen=True)
class ScheduleResult:
    """What happened. Check `ok`. Technician and slot are the place held after the operation."""

    ok: bool
    code: ResultCode
    message: str
    visit_id: int | None = None
    status: str | None = None
    technician_id: str | None = None
    technician: str | None = None
    slot: str | None = None
    filled: list[FilledPlace] = field(default_factory=list)


@dataclass(frozen=True)
class Visit:
    visit_id: int
    customer_id: str
    customer_name: str
    service_date: date
    appliance: str
    status: str
    needs_human: bool
    technician_id: str | None
    technician: str | None
    slot: str | None


@contextmanager
def use_transaction(connection: Connection | None) -> Iterator[Connection]:
    """Join the caller's transaction, or open a new one if none was given."""
    if connection is not None:
        yield connection
    else:
        with transaction() as new_connection:
            yield new_connection


def slots_for(preferred_slot: str | None) -> list[Slot]:
    """Turn a slot or slot word into slots. Returns [] for anything unclear, like after_lunch."""
    if preferred_slot in list(Slot):
        return [Slot(preferred_slot)]
    return SLOT_WORDS.get(preferred_slot or "", [])


# --- Looking up ---


def free_slots(service_date: date, *, connection: Connection | None = None) -> list[Slot]:
    """Return the slots with at least one free technician, earliest first."""
    with use_transaction(connection) as db:
        slots = db.scalars(
            text("""
                SELECT DISTINCT wanted.slot
                FROM technicians t CROSS JOIN unnest(CAST(:slots AS text[])) AS wanted(slot)
                WHERE t.is_active AND NOT EXISTS (
                    SELECT 1 FROM technician_schedule s
                    WHERE s.technician_id = t.technician_id AND s.service_date = :day
                      AND s.slot = wanted.slot AND s.status = 'active')
                ORDER BY wanted.slot
            """),
            {"slots": [slot.value for slot in Slot], "day": service_date},
        )
        return [Slot(slot) for slot in slots]


def is_blocked(customer_id: str, *, connection: Connection | None = None) -> bool:
    """True if the customer asked for no more automated calls."""
    with use_transaction(connection) as db:
        return bool(
            db.scalar(
                text("SELECT do_not_call FROM customers WHERE customer_id = :id"),
                {"id": customer_id},
            )
        )


# --- Operations that change a visit ---


def confirm_visit(visit_id: int, *, connection: Connection | None = None) -> ScheduleResult:
    """The customer agrees to the booked place."""
    with use_transaction(connection) as db:
        visit = lock_visit(db, visit_id)
        if visit is None:
            return _not_found(visit_id)
        return _refuse_if_closed(visit) or _confirm(db, visit)


def withdraw_confirmation(visit_id: int, *, connection: Connection | None = None) -> ScheduleResult:
    """The customer takes back a confirmation. The place is kept until they decide."""
    with use_transaction(connection) as db:
        visit = lock_visit(db, visit_id)
        if visit is None:
            return _not_found(visit_id)
        if refusal := _refuse_if_closed(visit):
            return refusal
        if visit.status not in AGREED:
            return _result(visit, ResultCode.UNCHANGED, "There is no confirmation to withdraw.")
        _set_status(db, visit_id, VisitStatus.PENDING_CONFIRMATION)
        return _changed(db, visit_id, "The confirmation was withdrawn. The place is still held.")


def request_reschedule(visit_id: int, *, connection: Connection | None = None) -> ScheduleResult:
    """The customer wants another time but has not chosen one yet. The place is kept."""
    with use_transaction(connection) as db:
        visit = lock_visit(db, visit_id)
        if visit is None:
            return _not_found(visit_id)
        if refusal := _refuse_if_closed(visit):
            return refusal
        # A waiting customer has no place to keep, so the visit simply stays on the waiting list.
        if visit.status in (VisitStatus.RESCHEDULE_REQUESTED, VisitStatus.WAITING_LIST):
            return _result(visit, ResultCode.UNCHANGED, "The customer is already waiting to move.")
        _set_status(db, visit_id, VisitStatus.RESCHEDULE_REQUESTED)
        return _changed(db, visit_id, "Another time was requested. The current place is held.")


def cancel_visit(visit_id: int, *, connection: Connection | None = None) -> ScheduleResult:
    """Cancel the visit and offer its place to the waiting list."""
    with use_transaction(connection) as db:
        visit = lock_visit(db, visit_id)
        if visit is None:
            return _not_found(visit_id)
        if visit.status == VisitStatus.UNDER_REVIEW:
            return _under_review(visit)
        return _cancel(db, visit)


def reschedule_visit(
    visit_id: int, preferred_slot: str, *, connection: Connection | None = None
) -> ScheduleResult:
    """Move the visit to a slot or slot word. If it is full, the current place is kept."""
    with use_transaction(connection) as db:
        visit = lock_visit(db, visit_id)
        if visit is None:
            return _not_found(visit_id)
        return _refuse_if_closed(visit) or _reschedule(db, visit, preferred_slot)


def add_to_waiting_list(
    visit_id: int, preferred_slot: str, *, connection: Connection | None = None
) -> ScheduleResult:
    """Release the visit's place and wait for the wanted slot instead."""
    with use_transaction(connection) as db:
        visit = lock_visit(db, visit_id)
        if visit is None:
            return _not_found(visit_id)
        if refusal := _refuse_if_closed(visit):
            return refusal
        wanted = slots_for(preferred_slot)
        if not wanted:
            return _invalid_slot(visit)

        already_waiting = db.scalar(
            text("""
                SELECT EXISTS (SELECT 1 FROM waiting_list
                WHERE visit_id = :id AND status = 'waiting' AND preferred_slot = :slot)
            """),
            {"id": visit_id, "slot": preferred_slot},
        )
        if visit.status == VisitStatus.WAITING_LIST and already_waiting:
            return _result(visit, ResultCode.UNCHANGED, "The customer is already waiting.")

        # Waiting for a slot that has a free place would never end, because nothing gets freed.
        available = [
            slot
            for slot in free_slots(visit.service_date, connection=db)
            if slot in wanted and slot != visit.slot
        ]
        if available:
            return _result(
                visit, ResultCode.PLACE_AVAILABLE, f"{available[0]} has a free place, so book it."
            )

        _save_waiting_entry(db, visit, preferred_slot)
        _set_status(db, visit_id, VisitStatus.WAITING_LIST)
        released = _release_place(db, visit_id)
        filled = _fill_freed_place(db, visit.service_date, released, visit.customer_id)
        if any(place.visit_id == visit_id for place in filled):
            # The released place let another waiting customer move, which freed a wanted slot.
            return _changed(db, visit_id, "A wanted place became free and was booked.", filled)
        return _changed(db, visit_id, f"Added to the waiting list for {preferred_slot}.", filled)


def hold_for_review(visit_id: int, *, connection: Connection | None = None) -> ScheduleResult:
    """Keep the place and let a person decide. Only resolve_review can change the visit now."""
    with use_transaction(connection) as db:
        visit = lock_visit(db, visit_id)
        if visit is None:
            return _not_found(visit_id)
        if visit.status == VisitStatus.CANCELLED:
            return _cancelled(visit)
        if visit.status == VisitStatus.UNDER_REVIEW and visit.needs_human:
            return _result(visit, ResultCode.UNCHANGED, "The visit is already under review.")
        _set_status(db, visit_id, VisitStatus.UNDER_REVIEW)
        _set_needs_human(db, visit_id, True)
        return _changed(db, visit_id, "The visit is held until a person reviews it.")


def flag_for_human(visit_id: int, *, connection: Connection | None = None) -> ScheduleResult:
    """Ask for a person without changing the visit status. Works for any status."""
    with use_transaction(connection) as db:
        visit = lock_visit(db, visit_id)
        if visit is None:
            return _not_found(visit_id)
        if visit.needs_human:
            return _result(visit, ResultCode.UNCHANGED, "A person was already asked to help.")
        _set_needs_human(db, visit_id, True)
        return _changed(db, visit_id, "A person was asked to help. The booking is unchanged.")


def resolve_review(
    visit_id: int,
    action: ReviewAction,
    slot: str | None = None,
    *,
    connection: Connection | None = None,
) -> ScheduleResult:
    """Apply a person's choice. needs_human is cleared only if the choice succeeds."""
    with use_transaction(connection) as db:
        visit = lock_visit(db, visit_id)
        if visit is None:
            return _not_found(visit_id)
        if action == ReviewAction.CANCEL:
            result = _cancel(db, visit)
        elif visit.status == VisitStatus.CANCELLED:
            result = _cancelled(visit)
        elif action == ReviewAction.CONFIRM:
            result = _confirm(db, visit)
        else:
            result = _reschedule(db, visit, slot)
        if result.ok:
            _set_needs_human(db, visit_id, False)
        return result


def save_repair_details(
    visit_id: int, details: RepairDetails, *, connection: Connection | None = None
) -> ScheduleResult:
    """Store what the customer said. A missing value never erases one that was saved before."""
    with use_transaction(connection) as db:
        visit = lock_visit(db, visit_id)
        if visit is None:
            return _not_found(visit_id)
        if visit.status == VisitStatus.CANCELLED:
            return _cancelled(visit)
        db.execute(
            text("""
                UPDATE visits SET
                    appliance = COALESCE(:appliance, appliance),
                    problem = COALESCE(:problem, problem),
                    landmark = COALESCE(:landmark, landmark),
                    preferred_slot = COALESCE(:preferred_slot, preferred_slot)
                WHERE visit_id = :id
            """),
            {
                "id": visit_id,
                "appliance": details.appliance,
                "problem": details.problem,
                "landmark": details.landmark,
                "preferred_slot": details.preferred_slot,
            },
        )
        return _changed(db, visit_id, "The repair details were saved.")


def set_last_call_outcome(
    visit_id: int, outcome: Decision, *, connection: Connection | None = None
) -> ScheduleResult:
    """Store how the latest call ended. The visit status is not changed."""
    with use_transaction(connection) as db:
        # Uses the same locks as the other operations, so a shared transaction cannot deadlock.
        if lock_visit(db, visit_id) is None:
            return _not_found(visit_id)
        db.execute(
            text("UPDATE visits SET last_call_outcome = :outcome WHERE visit_id = :id"),
            {"outcome": outcome.value, "id": visit_id},
        )
        return _changed(db, visit_id, f"The call outcome was saved as {outcome.value}.")


# --- Operations on a customer or call ---


def mark_opted_out(customer_id: str, *, connection: Connection | None = None) -> ScheduleResult:
    """Block automated calls to this customer. Their visit and place are not changed."""
    with use_transaction(connection) as db:
        found = db.execute(
            text("UPDATE customers SET do_not_call = true WHERE customer_id = :id"),
            {"id": customer_id},
        )
        if found.rowcount == 0:
            message = f"Customer {customer_id} was not found."
            return ScheduleResult(False, ResultCode.NOT_FOUND, message)
        return ScheduleResult(True, ResultCode.DONE, "The customer will not be called again.")


def record_call_response(
    call_id: str,
    turn: int,
    customer_id: str,
    customer_input: CustomerInput,
    *,
    visit_id: int | None = None,
    is_valid: bool = True,
    connection: Connection | None = None,
) -> bool:
    """Save one customer reply. Returns False if this turn was already saved, as in a retry."""
    with use_transaction(connection) as db:
        saved = db.execute(
            text("""
                INSERT INTO call_responses
                    (call_id, turn, customer_id, visit_id, input_type, input_value, is_valid)
                VALUES (:call_id, :turn, :customer_id, :visit_id, :type, :value, :is_valid)
                ON CONFLICT (call_id, turn) DO NOTHING
            """),
            {
                "call_id": call_id,
                "turn": turn,
                "customer_id": customer_id,
                "visit_id": visit_id,
                "type": customer_input.type.value,
                "value": customer_input.value,
                "is_valid": is_valid,
            },
        )
        return saved.rowcount == 1


# --- Locks ---


def lock_visit(db: Connection, visit_id: int) -> Visit | None:
    """Lock the visit's service date, then the visit itself, and return the visit."""
    service_date = db.scalar(
        text("SELECT service_date FROM visits WHERE visit_id = :id"), {"id": visit_id}
    )
    if service_date is None:
        return None
    _lock_date(db, service_date)
    return _load_visit(db, visit_id)


def _lock_date(db: Connection, service_date: date) -> None:
    """Allow one scheduling change per date at a time. The lock ends with the transaction."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(:namespace, :day)"),
        {"namespace": LOCK_NAMESPACE, "day": service_date.toordinal()},
    )


def _load_visit(db: Connection, visit_id: int) -> Visit:
    row = db.execute(
        text("""
            SELECT v.visit_id, v.customer_id, c.full_name AS customer_name, v.service_date,
                   v.appliance, v.status, v.needs_human,
                   s.technician_id, t.full_name AS technician, s.slot
            FROM visits v
            JOIN customers c USING (customer_id)
            LEFT JOIN technician_schedule s ON s.visit_id = v.visit_id AND s.status = 'active'
            LEFT JOIN technicians t ON t.technician_id = s.technician_id
            WHERE v.visit_id = :id
            FOR NO KEY UPDATE OF v
        """),
        {"id": visit_id},
    ).one()
    return Visit(**row._mapping)


# --- Shared steps. The caller already holds the locks. ---


def _confirm(db: Connection, visit: Visit) -> ScheduleResult:
    if visit.slot is None:
        return _result(visit, ResultCode.NO_PLACE, "The visit has no booked place to confirm.")
    if visit.status in AGREED:
        return _result(visit, ResultCode.UNCHANGED, "The visit was already confirmed.")
    _set_status(db, visit.visit_id, VisitStatus.CONFIRMED)
    return _changed(db, visit.visit_id, f"Confirmed for {visit.slot} with {visit.technician}.")


def _cancel(db: Connection, visit: Visit) -> ScheduleResult:
    if visit.status == VisitStatus.CANCELLED:
        return _result(visit, ResultCode.UNCHANGED, "The visit was already cancelled.")
    _set_status(db, visit.visit_id, VisitStatus.CANCELLED)
    _close_waiting_entry(db, visit)
    released = _release_place(db, visit.visit_id)
    filled = _fill_freed_place(db, visit.service_date, released)
    return _changed(db, visit.visit_id, "The visit was cancelled.", filled)


def _reschedule(db: Connection, visit: Visit, preferred_slot: str | None) -> ScheduleResult:
    wanted = slots_for(preferred_slot)
    if not wanted:
        return _invalid_slot(visit)

    if visit.slot in wanted:
        if visit.status in AGREED:
            return _result(visit, ResultCode.UNCHANGED, f"Already booked for {visit.slot}.")
        # The customer asked for the time they already have, so they agree to it.
        _set_status(db, visit.visit_id, VisitStatus.CONFIRMED)
        return _changed(db, visit.visit_id, f"The current time {visit.slot} fits and was kept.")

    with db.begin_nested() as savepoint:
        released = _release_place(db, visit.visit_id)
        booked = _book_first_free(db, visit.visit_id, visit.service_date, wanted)
        if booked is None:
            savepoint.rollback()  # Undoes the release, so the old place is kept.
    if booked is None:
        return _result(visit, ResultCode.SLOT_FULL, f"No free place for {preferred_slot}.")

    _set_status(db, visit.visit_id, VisitStatus.RESCHEDULED)
    _close_waiting_entry(db, visit)
    filled = _fill_freed_place(db, visit.service_date, released)
    return _changed(db, visit.visit_id, f"Moved to {booked}.", filled)


def _book_first_free(
    db: Connection, visit_id: int, service_date: date, slots: list[Slot]
) -> Slot | None:
    """Book the first free place, trying each slot and then each technician in order."""
    technician_ids = db.scalars(
        text("SELECT technician_id FROM technicians WHERE is_active ORDER BY technician_id")
    ).all()
    for slot in slots:
        for technician_id in technician_ids:
            # The unique index decides if the place is free, so two bookings can never both win.
            booked = db.scalar(
                text("""
                    INSERT INTO technician_schedule (technician_id, visit_id, service_date, slot)
                    VALUES (:technician_id, :visit_id, :day, :slot)
                    ON CONFLICT (technician_id, service_date, slot) WHERE status = 'active'
                    DO NOTHING RETURNING schedule_id
                """),
                {
                    "technician_id": technician_id,
                    "visit_id": visit_id,
                    "day": service_date,
                    "slot": slot.value,
                },
            )
            if booked is not None:
                return slot
    return None


def _release_place(db: Connection, visit_id: int) -> Slot | None:
    """Free the visit's place, if it has one, and return its slot."""
    slot = db.scalar(
        text("""
            UPDATE technician_schedule SET status = 'released', released_at = now()
            WHERE visit_id = :id AND status = 'active' RETURNING slot
        """),
        {"id": visit_id},
    )
    return Slot(slot) if slot else None


def _fill_freed_place(
    db: Connection, service_date: date, freed: Slot | None, leaving_customer: str | None = None
) -> list[FilledPlace]:
    """Give a freed place to the longest-waiting customer who wants that slot.

    If that customer already held another place, it is freed and filled in the same way.
    `leaving_customer` just gave up the freed slot, so it is never given back to them.
    """
    slots_to_fill = [freed] if freed else []
    filled: list[FilledPlace] = []
    while slots_to_fill and len(filled) < MAX_FILLS:
        slot = slots_to_fill.pop(0)
        entry = db.execute(
            text("""
                SELECT w.waiting_id, w.customer_id, w.appliance, v.visit_id
                FROM waiting_list w
                JOIN customers c USING (customer_id)
                -- The unique index allows one active visit per customer and date.
                LEFT JOIN visits v ON v.customer_id = w.customer_id
                    AND v.service_date = w.service_date AND v.status <> 'cancelled'
                WHERE w.status = 'waiting' AND w.service_date = :day
                  AND w.preferred_slot = ANY(:accepted)
                  AND NOT c.do_not_call
                  AND v.status IS DISTINCT FROM 'under_review'
                  AND w.customer_id IS DISTINCT FROM CAST(:skipped AS text)
                ORDER BY w.waiting_since, w.waiting_id
                LIMIT 1
            """),
            {
                "day": service_date,
                "accepted": [slot.value, *(w for w, slots in SLOT_WORDS.items() if slot in slots)],
                "skipped": leaving_customer if slot == freed else None,
            },
        ).one_or_none()
        if entry is None:
            continue

        visit_id = entry.visit_id
        if visit_id is None:
            visit_id = db.scalar(
                text("""
                    INSERT INTO visits (customer_id, service_date, appliance)
                    VALUES (:customer_id, :day, :appliance) RETURNING visit_id
                """),
                {
                    "customer_id": entry.customer_id,
                    "day": service_date,
                    "appliance": entry.appliance,
                },
            )
        old_slot = _release_place(db, visit_id)
        if old_slot:
            slots_to_fill.append(old_slot)
        if _book_first_free(db, visit_id, service_date, [slot]) is None:
            # Impossible while the date is locked. Raising undoes the whole transaction.
            raise RuntimeError(f"The freed place at {slot} was taken by someone else.")
        # Nobody has called this customer about the new time yet.
        _set_status(db, visit_id, VisitStatus.PENDING_CONFIRMATION)
        db.execute(
            text("""
                UPDATE waiting_list SET status = 'filled', visit_id = :visit_id
                WHERE waiting_id = :waiting_id
            """),
            {"visit_id": visit_id, "waiting_id": entry.waiting_id},
        )
        visit = _load_visit(db, visit_id)
        filled.append(
            FilledPlace(
                customer_id=visit.customer_id,
                customer_name=visit.customer_name,
                visit_id=visit.visit_id,
                technician_id=str(visit.technician_id),
                technician=str(visit.technician),
                slot=slot.value,
            )
        )
    return filled


def _save_waiting_entry(db: Connection, visit: Visit, preferred_slot: str) -> None:
    """Link the customer's waiting entry to the visit. An older entry keeps its waiting time."""
    values = {
        "customer_id": visit.customer_id,
        "visit_id": visit.visit_id,
        "day": visit.service_date,
        "appliance": visit.appliance,
        "slot": preferred_slot,
    }
    db.execute(
        text("""
            INSERT INTO waiting_list
                (customer_id, visit_id, service_date, appliance, preferred_slot)
            VALUES (:customer_id, :visit_id, :day, :appliance, :slot)
            ON CONFLICT (customer_id) WHERE status = 'waiting' DO UPDATE SET
                visit_id = EXCLUDED.visit_id,
                service_date = EXCLUDED.service_date,
                appliance = EXCLUDED.appliance,
                preferred_slot = EXCLUDED.preferred_slot
        """),
        values,
    )


def _close_waiting_entry(db: Connection, visit: Visit) -> None:
    db.execute(
        text("""
            UPDATE waiting_list SET status = 'closed'
            WHERE customer_id = :customer_id AND service_date = :day AND status = 'waiting'
        """),
        {"customer_id": visit.customer_id, "day": visit.service_date},
    )


def _set_status(db: Connection, visit_id: int, status: VisitStatus) -> None:
    db.execute(
        text("UPDATE visits SET status = :status WHERE visit_id = :id"),
        {"status": status.value, "id": visit_id},
    )


def _set_needs_human(db: Connection, visit_id: int, needs_human: bool) -> None:
    db.execute(
        text("UPDATE visits SET needs_human = :needs_human WHERE visit_id = :id"),
        {"needs_human": needs_human, "id": visit_id},
    )


# --- Building results ---


def _result(
    visit: Visit, code: ResultCode, message: str, filled: list[FilledPlace] | None = None
) -> ScheduleResult:
    return ScheduleResult(
        ok=code in (ResultCode.DONE, ResultCode.UNCHANGED),
        code=code,
        message=message,
        visit_id=visit.visit_id,
        status=visit.status,
        technician_id=visit.technician_id,
        technician=visit.technician,
        slot=visit.slot,
        filled=filled or [],
    )


def _changed(
    db: Connection, visit_id: int, message: str, filled: list[FilledPlace] | None = None
) -> ScheduleResult:
    """Read the visit again, so the result shows its new status and place."""
    return _result(_load_visit(db, visit_id), ResultCode.DONE, message, filled)


def _not_found(visit_id: int) -> ScheduleResult:
    return ScheduleResult(False, ResultCode.NOT_FOUND, f"Visit {visit_id} was not found.")


def _cancelled(visit: Visit) -> ScheduleResult:
    return _result(visit, ResultCode.VISIT_CANCELLED, "The visit is cancelled.")


def _under_review(visit: Visit) -> ScheduleResult:
    return _result(visit, ResultCode.UNDER_REVIEW, "The visit is waiting for a person to decide.")


def _invalid_slot(visit: Visit) -> ScheduleResult:
    return _result(visit, ResultCode.INVALID_SLOT, "The requested time is missing or not clear.")


def _refuse_if_closed(visit: Visit) -> ScheduleResult | None:
    """Refuse automatic changes to a visit that is cancelled or waiting for a person."""
    if visit.status == VisitStatus.CANCELLED:
        return _cancelled(visit)
    if visit.status == VisitStatus.UNDER_REVIEW:
        return _under_review(visit)
    return None
