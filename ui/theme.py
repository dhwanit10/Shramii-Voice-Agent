"""Colours, labels and chart style for the console.

This is the one place that says what a status is called and which colour it has.
The reasons behind the choices are in DESIGN.md.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Final, Literal, NamedTuple

import plotly.graph_objects as go
import streamlit as st

STYLES_PATH: Final = Path(__file__).with_name("styles.css")

FONT_STACK: Final = (
    "'Anek Devanagari', 'Segoe UI', 'Nirmala UI', 'Noto Sans Devanagari', sans-serif"
)

# Surfaces, lines and text. Used in styles.css as var(--sh-<name>).
# .streamlit/config.toml repeats some of these values.
TOKENS: Final[dict[str, str]] = {
    "page": "#F2F5F8",
    "surface": "#FFFFFF",
    "sunken": "#E6ECF1",
    "line": "#C9D4DC",
    "line-soft": "#DCE4EA",
    "ink": "#12232F",
    "ink-2": "#445865",
    "ink-3": "#5A6C78",
    "accent": "#0B5C98",
    "accent-deep": "#064C7E",
    "accent-mark": "#0B68AB",
    "accent-tint": "#E2EFF9",
}


class Tone(NamedTuple):
    """One colour family: text on its tint, the tint, and the solid mark."""

    text: str
    tint: str
    mark: str


TONES: Final[dict[str, Tone]] = {
    "green": Tone("#1A7447", "#E4F3EA", "#1F9D5B"),
    "yellow": Tone("#8A5A00", "#FBF0D2", "#C48600"),
    "teal": Tone("#0B7285", "#DFF2F5", "#0E8CA3"),
    "plum": Tone("#8A3F68", "#F7E8F0", "#A03A78"),
    "violet": Tone("#6246B0", "#ECE8FA", "#6F52C4"),
    "orange": Tone("#B4430C", "#FDEADF", "#E0591B"),
    "red": Tone("#B3202E", "#FCE6E8", "#C9283A"),
    "blue": Tone("#075A97", "#E2EFF9", "#0B68AB"),
    "slate": Tone("#526572", "#E8EDF1", "#738691"),
    "ink": Tone("#24343F", "#DEE5EA", "#24343F"),
}


class Style(NamedTuple):
    """The label people read and the name of its colour in TONES."""

    label: str
    tone: str


Kind = Literal["visit", "decision", "priority", "case", "place", "step", "sync", "batch", "system"]

VISIT_STATUS: Final[dict[str, Style]] = {
    "pending_confirmation": Style("Not confirmed yet", "slate"),
    "confirmed": Style("Confirmed", "green"),
    "reschedule_requested": Style("Wants a new time", "yellow"),
    "rescheduled": Style("Rescheduled", "teal"),
    "cancelled": Style("Cancelled", "plum"),
    "waiting_list": Style("Waiting list", "violet"),
    "under_review": Style("Under review", "orange"),
}

# The order is also the chart order: neighbouring colours were checked for
# colour-blind separation in this order, so do not reorder it.
DECISION: Final[dict[str, Style]] = {
    "scheduled": Style("Scheduled", "green"),
    "waiting_list": Style("Waiting list", "violet"),
    "reschedule_requested": Style("Wants a new time", "yellow"),
    "cancelled": Style("Cancelled", "plum"),
    "human_handoff": Style("Sent to a person", "orange"),
    "no_answer": Style("No answer", "slate"),
    "invalid_input": Style("Wrong keys only", "slate"),
    "opted_out": Style("Do not call", "ink"),
}

PRIORITY: Final[dict[str, Style]] = {
    "urgent": Style("Urgent", "red"),
    "high": Style("High", "orange"),
    "normal": Style("Normal", "blue"),
    "low": Style("Low", "slate"),
}

CASE_STATUS: Final[dict[str, Style]] = {
    "pending": Style("Waiting for a person", "orange"),
    "assigned": Style("Assigned", "blue"),
    "resolved": Style("Resolved", "green"),
}

PLACE_STATE: Final[dict[str, Style]] = {
    "held": Style("Held", "blue"),
    "under_review": Style("Under review", "orange"),
    "free": Style("Free", "slate"),
}

STEP_STATE: Final[dict[str, Style]] = {
    "done": Style("Done", "green"),
    "running": Style("Running", "blue"),
    "waiting": Style("Waiting for customer", "yellow"),
    "skipped": Style("Skipped", "slate"),
    "failed": Style("Failed", "red"),
}

SYNC_STATE: Final[dict[str, Style]] = {
    "pending": Style("Sync pending", "yellow"),
    "synced": Style("Synced", "slate"),
}

# One customer while all customers are being called.
BATCH_STATE: Final[dict[str, Style]] = {
    "waiting": Style("Not called yet", "slate"),
    "running": Style("On the call", "blue"),
    "done": Style("Finished", "green"),
    "failed": Style("Failed", "red"),
}

SYSTEM_STATE: Final[dict[str, Style]] = {
    "connected": Style("Connected", "green"),
    "down": Style("Not connected", "red"),
    "ready": Style("Ready", "green"),
    "not_built": Style("Not built yet", "slate"),
    "no_key": Style("No key", "yellow"),
    "on": Style("On", "green"),
    "off": Style("Off", "slate"),
    "answered": Style("Answered", "green"),
    "handed_over": Style("Would go to a person", "orange"),
}

STYLES: Final[dict[str, dict[str, Style]]] = {
    "visit": VISIT_STATUS,
    "decision": DECISION,
    "priority": PRIORITY,
    "case": CASE_STATUS,
    "place": PLACE_STATE,
    "step": STEP_STATE,
    "sync": SYNC_STATE,
    "batch": BATCH_STATE,
    "system": SYSTEM_STATE,
}

INTENT_LABELS: Final[dict[str, str]] = {
    "confirm": "Confirm the visit",
    "cancel": "Cancel the visit",
    "reschedule": "Change the time",
    "not_available": "Will not be home",
    "give_details": "Gave repair details",
    "ask_question": "Asked a question",
    "accept_offer": "Accepted the offered time",
    "decline_offer": "Declined the offered time",
    "keep_current": "Keep the current time",
    "opt_out": "Do not call again",
    "unsupported": "Something else",
}

INPUT_LABELS: Final[dict[str, str]] = {
    "dtmf": "Pressed a key",
    "speech": "Spoke",
    "no_answer": "No answer",
    "hangup": "Customer hung up",
}

NODE_LABELS: Final[dict[str, str]] = {
    "calling_agent": "Calling agent",
    "wait_for_customer": "Wait for customer",
    "detail_agent": "Detail agent",
    "decision_agent": "Decision agent",
    "rag_tool": "Knowledge search",
    "scheduling_tool": "Scheduling",
    "human_handoff": "Hand over to a person",
    "persistence": "Save the call",
}

SLOTS: Final[tuple[str, ...]] = ("09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00")


def humanise(value: object) -> str:
    """Turn an unknown code such as ``part_ordered`` into ``Part ordered``."""
    text = str(value if value is not None else "").replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else "Unknown"


def style_for(kind: str, value: object) -> Style:
    """Label and colour for a value. An unknown value gets grey and its own name."""
    return STYLES.get(kind, {}).get(str(value)) or Style(humanise(value), "slate")


def slot_label(slot: object) -> str:
    """Write ``09:00-11:00`` with a proper range dash."""
    return str(slot if slot is not None else "").replace("-", "\u2013")


@lru_cache(maxsize=4)
def _css(modified: float) -> str:
    # `modified` is only the cache key: editing styles.css shows up on a rerun.
    tokens = "".join(f"--sh-{name}:{value};" for name, value in TOKENS.items())
    tones = "".join(
        f".sh-t-{name}{{--t-text:{t.text};--t-tint:{t.tint};--t-mark:{t.mark};}}"
        for name, t in TONES.items()
    )
    sheet = STYLES_PATH.read_text(encoding="utf-8")
    if "<" in sheet:
        # Streamlit's HTML cleaner would silently drop every style on the page.
        raise ValueError("ui/styles.css must not contain '<', not even in a comment.")
    return f":root{{{tokens}}}\n{tones}\n{sheet}"


def load_css() -> None:
    """Add the console styles. Call once per run, right after set_page_config."""
    st.html(f"<style>{_css(STYLES_PATH.stat().st_mtime)}</style>")


def plotly_template() -> go.layout.Template:
    """Chart style: no frame, faint grid, one font, quiet axes."""
    axis = {
        "gridcolor": TOKENS["line-soft"],
        "linecolor": TOKENS["line"],
        "zeroline": False,
        "tickfont": {"size": 14, "color": TOKENS["ink-2"]},
        "ticklabelstandoff": 8,
        "automargin": True,
    }
    return go.layout.Template(
        layout={
            "font": {"family": FONT_STACK, "size": 14, "color": TOKENS["ink"]},
            "paper_bgcolor": "rgba(0,0,0,0)",
            "plot_bgcolor": "rgba(0,0,0,0)",
            "colorway": [TONES[t].mark for t in ("blue", "orange", "green", "violet", "yellow")],
            "margin": {"l": 0, "r": 8, "t": 8, "b": 0},
            "xaxis": axis,
            "yaxis": axis,
            "hoverlabel": {
                "bgcolor": TOKENS["ink"],
                "bordercolor": TOKENS["ink"],
                "font": {"family": FONT_STACK, "size": 14, "color": "#FFFFFF"},
            },
            "legend": {
                "orientation": "h",
                "x": 0,
                "xanchor": "left",
                "y": 1.02,
                "yanchor": "bottom",
                "traceorder": "normal",
                "font": {"size": 14, "color": TOKENS["ink-2"]},
            },
            "barcornerradius": 0,
        }
    )
