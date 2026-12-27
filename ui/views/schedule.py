"""Schedule: the board, a table that can be filtered, and the waiting list."""

from __future__ import annotations

import streamlit as st

from app.schemas import VisitStatus
from app.services import queries
from ui import components as c
from ui import shared, theme
from ui.views import dashboard

# Cancelled and waiting-list visits hold no place, so they are never in the schedule.
STATUSES = [
    status
    for status in VisitStatus
    if status not in (VisitStatus.CANCELLED, VisitStatus.WAITING_LIST)
]


def render() -> None:
    shared.start_page("Schedule", "Which technician visits whom, and who is waiting for a place.")
    board = queries.schedule_board()
    names = {row["technician_id"]: row["technician"] for row in board}

    c.section("Places", "The folded corner shows the visit status.")
    c.slot_board(dashboard.places(board), list(names.values()))

    c.section("Visits")
    first, second, _ = st.columns([1, 1, 2])
    technician = first.selectbox(
        "Technician",
        [None, *names],
        format_func=lambda key: names.get(key, "All technicians"),
        key="schedule-technician",
    )
    status = second.selectbox(
        "Status",
        [None, *STATUSES],
        format_func=lambda key: theme.style_for("visit", key).label if key else "All statuses",
        key="schedule-status",
    )
    rows = queries.schedule_rows(technician, status)
    if rows:
        c.data_table(
            [
                {
                    **row,
                    "appliance": shared.plain(row["appliance"]),
                    "problem": shared.plain(row["problem"]),
                    "needs_human": "Yes" if row["needs_human"] else "No",
                }
                for row in rows
            ],
            {
                "technician": "Technician",
                "slot": "Time",
                "customer": "Customer",
                "appliance": "Appliance",
                "problem": "Problem",
                "landmark": "Landmark",
                "status": "Status",
                "needs_human": "Needs a person",
            },
            {"status": "visit"},
        )
    else:
        c.empty_state("No visits match", "Choose another technician or status.")

    c.section("Waiting list", "Longest wait first. A freed place goes to the first match.")
    waiting = queries.waiting_list_rows()
    if waiting:
        c.data_table(
            [
                {
                    "customer": row["customer"],
                    "appliance": shared.plain(row["appliance"]),
                    "slot": row["preferred_slot"],
                    "since": shared.show_moment(row["waiting_since"]),
                    "calls": "Do not call" if row["do_not_call"] else "Allowed",
                }
                for row in waiting
            ],
            {
                "customer": "Customer",
                "appliance": "Appliance",
                "slot": "Wants",
                "since": "Waiting since",
                "calls": "Automated calls",
            },
        )
    else:
        c.empty_state("Nobody is waiting", "Customers without a place appear here.")
