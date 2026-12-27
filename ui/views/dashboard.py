"""Dashboard: tomorrow in figures, places and call outcomes, always up to date."""

from __future__ import annotations

from typing import Any

import streamlit as st

from app.services import queries
from ui import components as c
from ui import shared

REFRESH_SECONDS = 5


def render() -> None:
    shared.start_page(
        "Tomorrow's visits", "Who has confirmed, who still needs a call, and where there is room."
    )
    with st.container(key="live-dashboard"):
        _live()


@st.fragment(run_every=REFRESH_SECONDS)
@shared.safe
def _live() -> None:
    # Everything is read before anything is drawn, so the page never shows half an update.
    metrics = queries.dashboard_metrics()
    board = queries.schedule_board()

    c.kpi_row(figures(metrics))
    c.section("Places", "The folded corner shows the visit status. Updates every 5 seconds.")
    c.slot_board(places(board), [row["technician"] for row in board])
    c.section("Calls and workload")
    left, right = st.columns(2, gap="large")
    with left:
        c.call_outcomes_chart(metrics["call_outcomes"], note="Latest call for each visit")
    with right:
        c.technician_workload_chart(workload(board), note="Four places each")


def figures(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    free = sum(row["free"] for row in metrics["workload"])
    return [
        {"label": "Total visits", "value": metrics["total_visits"], "note": "With cancelled ones"},
        {"label": "Confirmed", "value": metrics["confirmed"], "tone": "green"},
        {"label": "Rescheduled", "value": metrics["rescheduled"], "tone": "teal"},
        {"label": "Cancelled", "value": metrics["cancelled"], "tone": "plum"},
        {"label": "No answer", "value": metrics["no_answer"], "tone": "slate"},
        {"label": "Waiting list", "value": metrics["waiting_list_customers"], "tone": "violet"},
        {"label": "Need a person", "value": metrics["human_cases"], "tone": "orange"},
        {
            "label": "Technicians available",
            "value": metrics["technicians_available"],
            "note": f"{free} {'place' if free == 1 else 'places'} free",
        },
    ]


def places(board: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn the schedule board into tickets."""
    tickets = []
    for row in board:
        for slot, visit in row["slots"].items():
            ticket = {"technician": row["technician"], "slot": slot, "state": "free"}
            if visit is not None:
                ticket |= {
                    "state": "under_review" if visit["status"] == "under_review" else "held",
                    "customer_id": visit["customer_id"],
                    "customer_name": visit["customer"],
                    "appliance": visit["appliance"],
                    "status": visit["status"],
                    "needs_human": visit["needs_human"],
                }
            tickets.append(ticket)
    return tickets


def workload(board: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tickets = places(board)
    return [
        {
            "technician": row["technician"],
            **{
                state: sum(
                    1
                    for ticket in tickets
                    if ticket["technician"] == row["technician"] and ticket["state"] == state
                )
                for state in ("held", "under_review", "free")
            },
        }
        for row in board
    ]
