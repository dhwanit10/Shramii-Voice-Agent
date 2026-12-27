"""Call logs: every step the agents took in one call."""

from __future__ import annotations

import streamlit as st

from app.simulation import runner
from ui import components as c
from ui import shared, theme


def render() -> None:
    shared.start_page(
        "Call logs",
        "Every step of one call: what went in, what came out and what changed.",
        uses_ai=True,
    )
    calls = {row["call_id"]: row for row in runner.list_calls()}
    if not calls:
        c.empty_state("No finished calls yet", "Call a customer or call everyone, then come back.")
        return

    def label(call_id: str) -> str:
        row = calls[call_id]
        result = theme.style_for("decision", row["decision"]).label
        return f"{row['customer_name']}, {result}, {shared.show_moment(row['finished_at'])}"

    chosen = st.selectbox("Call", list(calls), format_func=label, key="log-call")
    log = runner.get_call_log(chosen)
    if log is None:
        c.empty_state("This call is no longer saved", "The demo data was reset. Reload the page.")
        return

    history, summary = st.columns([1.7, 1], gap="medium")
    entries = log.get("execution_logs") or []
    errors = [entry["error"] for entry in entries if entry.get("error")]
    with summary:
        handoff = log.get("handoff")
        c.info_panel(
            "Final status",
            [("decision", log.get("decision")), ("priority", log.get("priority"))],
            log.get("reason"),
            [
                ("Customer", f"{calls[chosen]['customer_name']} ({log.get('customer_id')})"),
                ("Person", "A case was opened" if handoff else "Not needed"),
                ("Steps", len(entries)),
                ("Errors", len(errors) or "None"),
            ],
        )
        if log.get("extracted_details"):
            c.json_panel(log["extracted_details"], "Repair details")
        c.call_transcript(
            shared.turns(log.get("transcript")), calls[chosen]["customer_name"], "Call ended"
        )
    with history:
        for error in errors:
            c.banner("error", "A step failed", error)
        c.section("Steps", "Open a step to see its input, output and what changed.")
        c.execution_timeline(shared.steps(entries))
