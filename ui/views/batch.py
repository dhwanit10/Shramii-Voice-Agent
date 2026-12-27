"""Call everyone: run the confirmation call for all ten customers with a prepared script."""

from __future__ import annotations

import streamlit as st

from app.simulation import batch
from ui import components as c
from ui import shared

REFRESH_SECONDS = 2


def render() -> None:
    shared.start_page(
        "Call everyone",
        "Runs all ten confirmation calls with prepared customer replies. No real phone rings.",
        uses_ai=True,
    )
    running = batch.batch_status().running
    if st.button("Call all ten customers", type="primary", key="batch-open", disabled=running):
        _confirm()
    with st.container(key="live-batch"):
        # The calls run on the server, so leaving this page does not stop them.
        st.fragment(_live, run_every=REFRESH_SECONDS if running else None)(running)


@st.dialog("Call all ten customers?")
def _confirm() -> None:
    st.write(
        "The demo data is reset first, so earlier calls, cases and changes are deleted. "
        "Then ten calls run one after another."
    )
    with st.container(horizontal=True):
        confirmed = st.button("Reset and call", type="primary", key="batch-confirm")
        if st.button("Not now", key="batch-cancel"):
            st.rerun()
    if confirmed:
        shared.forget_call()
        if not batch.start_batch():
            shared.say("info", "Calls are already running", "Their progress is shown below.")
        st.rerun()


@shared.safe
def _live(was_running: bool) -> None:
    status = batch.batch_status()
    if was_running and not status.running:
        st.rerun()  # Turns the button on again and stops the refresh.
    if status.error:
        c.banner("error", "The calls stopped early", status.error)
    if not status.rows:
        if status.running:
            c.empty_state("Getting ready", "The demo data is being reset.")
        else:
            c.empty_state("No calls yet", "Each customer and their result will be listed here.")
        return

    finished = sum(1 for row in status.rows if row.state in ("done", "failed"))
    st.progress(finished / len(status.rows), f"{finished} of {len(status.rows)} calls finished")
    if not status.running and not status.error:
        waiting = sum(1 for row in status.rows if row.needs_human)
        c.banner(
            "success",
            f"All {len(status.rows)} calls are finished",
            f"{waiting} need a person. They are listed under Cases for a person."
            if waiting
            else "",
        )
    c.data_table(
        [
            {
                "customer": f"{row.customer_name} ({row.customer_id})",
                "state": row.state,
                "outcome": row.call_outcome,
                "visit": row.visit_status,
                "details": shared.details_text(row.details) or "None given",
                "decision": row.reason or row.error,
                "human": "Yes" if row.needs_human else "No",
            }
            if row.state in ("done", "failed")
            else {"customer": f"{row.customer_name} ({row.customer_id})", "state": row.state}
            for row in status.rows
        ],
        {
            "customer": "Customer",
            "state": "Call",
            "outcome": "Outcome",
            "visit": "Visit",
            "details": "Details given",
            "decision": "Decision",
            "human": "Needs a person",
        },
        {"state": "batch", "outcome": "decision", "visit": "visit"},
        missing="\u2013",
    )
