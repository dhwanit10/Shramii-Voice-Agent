"""Read-only queries for the UI and the call graph. Everything returned is a plain dict or list.

Like scheduling.py, each function can join the caller's transaction through `connection`.
Where a service date can be given, the default is the date of the stored visits.
"""

from collections.abc import Iterable
from datetime import date
from functools import lru_cache
from typing import Any

from sqlalchemy import Connection, RowMapping, text

from app.config import PROJECT_ROOT
from app.db import seed
from app.db.mongo import MongoCollection
from app.schemas import Decision, HandoffStatus, Slot, VisitStatus
from app.services.scheduling import use_transaction

SCHEDULE_FILE = PROJECT_ROOT / "sql" / "tomorrow_schedule.sql"
TOMORROW_IN_SQL = "(now() AT TIME ZONE 'Asia/Kolkata')::date + 1"

# One row per customer with their newest visit. An active visit comes before a cancelled one.
CUSTOMER_QUERY = text("""
    SELECT c.customer_id, c.full_name AS customer, c.phone, c.address, c.preferred_language,
           c.do_not_call, v.visit_id, v.service_date, v.appliance, v.problem, v.landmark,
           v.preferred_slot, v.status, v.needs_human, v.last_call_outcome,
           s.slot, s.technician_id, t.full_name AS technician, w.preferred_slot AS waiting_for
    FROM customers c
    LEFT JOIN LATERAL (
        SELECT * FROM visits WHERE visits.customer_id = c.customer_id
        ORDER BY service_date DESC, status = 'cancelled', visit_id DESC LIMIT 1
    ) v ON true
    LEFT JOIN technician_schedule s ON s.visit_id = v.visit_id AND s.status = 'active'
    LEFT JOIN technicians t ON t.technician_id = s.technician_id
    LEFT JOIN waiting_list w ON w.customer_id = c.customer_id AND w.status = 'waiting'
    WHERE CAST(:customer_id AS text) IS NULL OR c.customer_id = :customer_id
    ORDER BY c.customer_id
""")


def get_customer_visit(
    customer_id: str, *, connection: Connection | None = None
) -> dict[str, Any] | None:
    """Return the customer with their visit and booked place, or None if they do not exist.

    The visit fields are None for a customer without a visit. `slot`, `technician_id` and
    `technician` are None when no place is booked. `waiting_for` is the slot they are waiting for.
    """
    with use_transaction(connection) as db:
        row = db.execute(CUSTOMER_QUERY, {"customer_id": customer_id}).mappings().one_or_none()
        return dict(row) if row else None


def list_customers(*, connection: Connection | None = None) -> list[dict[str, Any]]:
    """Return every customer in ID order, with the same fields as get_customer_visit."""
    with use_transaction(connection) as db:
        return _dicts(db.execute(CUSTOMER_QUERY, {"customer_id": None}).mappings())


def dashboard_metrics(
    service_date: date | None = None, *, connection: Connection | None = None
) -> dict[str, Any]:
    """Return the dashboard numbers for one service date.

    - total_visits: all visits, including cancelled ones and ones made from the waiting list.
    - confirmed, cancelled, rescheduled: visits with that status now.
    - no_answer: visits whose latest call was not answered.
    - waiting_list_customers: customers still waiting for a place.
    - human_cases: handoff cases, for any date, that nobody has resolved yet.
    - technicians_available: active technicians who still have at least one free place.
    - call_outcomes: visits per latest call outcome. Visits not called yet are not counted.
    - workload: booked and free places for each technician.
    """
    with use_transaction(connection) as db:
        day = service_date or seed.get_service_date(db)
        statuses = _count_by(db, "status", day)
        outcomes = _count_by(db, "last_call_outcome", day)
        waiting = db.scalar(
            text("""
                SELECT count(*) FROM waiting_list WHERE service_date = :day AND status = 'waiting'
            """),
            {"day": day},
        )
        # Every case is saved in PostgreSQL first, so this works when MongoDB is down.
        human_cases = db.scalar(
            text("""
                SELECT count(*) FROM mongo_outbox
                WHERE collection = :collection AND document ->> 'status' <> :resolved
            """),
            {
                "collection": MongoCollection.HUMAN_HANDOFF_CASES.value,
                "resolved": HandoffStatus.RESOLVED.value,
            },
        )
        workload = _dicts(
            db.execute(
                text("""
                    SELECT t.technician_id, t.full_name AS technician,
                           count(s.slot) AS booked, :slots - count(s.slot) AS free
                    FROM technicians t
                    LEFT JOIN technician_schedule s ON s.technician_id = t.technician_id
                        AND s.service_date = :day AND s.status = 'active'
                    WHERE t.is_active
                    GROUP BY t.technician_id ORDER BY t.technician_id
                """),
                {"day": day, "slots": len(Slot)},
            ).mappings()
        )
    return {
        "service_date": day,
        "total_visits": sum(statuses.values()),
        "confirmed": statuses.get(VisitStatus.CONFIRMED, 0),
        "cancelled": statuses.get(VisitStatus.CANCELLED, 0),
        "rescheduled": statuses.get(VisitStatus.RESCHEDULED, 0),
        "no_answer": outcomes.get(Decision.NO_ANSWER, 0),
        "waiting_list_customers": waiting or 0,
        "human_cases": human_cases or 0,
        "technicians_available": sum(1 for row in workload if row["free"] > 0),
        "call_outcomes": {outcome.value: outcomes.get(outcome, 0) for outcome in Decision},
        "workload": workload,
    }


def schedule_rows(
    technician_id: str | None = None,
    status: VisitStatus | None = None,
    service_date: date | None = None,
    *,
    connection: Connection | None = None,
) -> list[dict[str, Any]]:
    """Return the booked places from sql/tomorrow_schedule.sql, by technician and slot.

    Cancelled and waiting-list visits hold no place, so they never appear here.
    """
    with use_transaction(connection) as db:
        rows = db.execute(
            text(f"""
                SELECT * FROM ({_schedule_sql()}) AS schedule
                WHERE (CAST(:technician_id AS text) IS NULL OR technician_id = :technician_id)
                  AND (CAST(:status AS text) IS NULL OR status = :status)
                ORDER BY technician_id, slot
            """),
            {
                "service_date": service_date or seed.get_service_date(db),
                "technician_id": technician_id,
                "status": status.value if status else None,
            },
        )
        return _dicts(rows.mappings())


def schedule_board(
    service_date: date | None = None, *, connection: Connection | None = None
) -> list[dict[str, Any]]:
    """Return one row per active technician. `slots` has all four slots, and None means free."""
    with use_transaction(connection) as db:
        booked = {
            (row["technician_id"], row["slot"]): row
            for row in schedule_rows(service_date=service_date, connection=db)
        }
        technicians = db.execute(
            text("""
                SELECT technician_id, full_name AS technician FROM technicians
                WHERE is_active ORDER BY technician_id
            """)
        )
        return [
            {
                "technician_id": row.technician_id,
                "technician": row.technician,
                "slots": {slot.value: booked.get((row.technician_id, slot.value)) for slot in Slot},
            }
            for row in technicians
        ]


def waiting_list_rows(*, connection: Connection | None = None) -> list[dict[str, Any]]:
    """Return the customers still waiting for a place, longest-waiting first."""
    with use_transaction(connection) as db:
        rows = db.execute(
            text("""
                SELECT w.waiting_id, w.customer_id, c.full_name AS customer, w.appliance,
                       w.preferred_slot, w.waiting_since, w.service_date, w.visit_id, c.do_not_call
                FROM waiting_list w JOIN customers c USING (customer_id)
                WHERE w.status = 'waiting' ORDER BY w.waiting_since, w.waiting_id
            """)
        )
        return _dicts(rows.mappings())


def list_calls(limit: int = 50, *, connection: Connection | None = None) -> list[dict[str, Any]]:
    """Return the finished calls, newest first. This works when MongoDB is down."""
    with use_transaction(connection) as db:
        rows = db.execute(
            text("""
                SELECT o.call_id, c.customer_id, c.full_name AS customer_name,
                       o.document ->> 'decision' AS decision, o.document ->> 'reason' AS reason,
                       o.updated_at AS finished_at
                FROM mongo_outbox o
                JOIN customers c ON c.customer_id = o.document ->> 'customer_id'
                WHERE o.collection = :collection
                ORDER BY o.updated_at DESC, o.outbox_id DESC LIMIT :limit
            """),
            {"collection": MongoCollection.AGENT_DECISION_LOGS.value, "limit": limit},
        )
        return _dicts(rows.mappings())


def service_date_status(*, connection: Connection | None = None) -> dict[str, Any]:
    """Compare the stored service date with tomorrow in India. It is None without any visits."""
    with use_transaction(connection) as db:
        stored = seed.get_service_date(db)
    expected = seed.tomorrow()
    return {
        "service_date": stored,
        "expected_date": expected,
        "is_out_of_date": stored != expected,
    }


@lru_cache
def _schedule_sql() -> str:
    """Load the schedule query, with its fixed "tomorrow" replaced by a parameter.

    The file stays the only copy of the query and can also be run on its own.
    """
    query = SCHEDULE_FILE.read_text(encoding="utf-8")
    if TOMORROW_IN_SQL not in query:
        raise RuntimeError(f"{SCHEDULE_FILE.name} must contain: {TOMORROW_IN_SQL}")
    return query.replace(TOMORROW_IN_SQL, ":service_date").strip().removesuffix(";")


def _count_by(db: Connection, column: str, day: date | None) -> dict[str, int]:
    """Count visits per value of a column. The column name comes only from this file."""
    rows = db.execute(
        text(f"""
            SELECT {column} AS value, count(*) AS total FROM visits
            WHERE service_date = :day AND {column} IS NOT NULL GROUP BY {column}
        """),
        {"day": day},
    )
    return {row.value: row.total for row in rows}


def _dicts(rows: Iterable[RowMapping]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]
