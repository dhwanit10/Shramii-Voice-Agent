"""What every page needs: header with banners, error handling, the reset action, wording."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from functools import wraps
from typing import Any
from zoneinfo import ZoneInfo

import streamlit as st

from app.config import TIMEZONE, ConfigError
from app.db.common import DatabaseUnavailableError
from app.services import status
from app.services.status import SystemStatus
from ui import components as c
from ui import theme

logger = logging.getLogger(__name__)

WATCH_SECONDS = 10


# --------------------------------------------------------------------------- wording


def show_date(value: date | None) -> str:
    return f"{value:%A} {value.day} {value:%B}" if value else "No visits loaded"


def as_datetime(value: datetime | str | None) -> datetime | None:
    """Read a stored time, which is a date object or ISO text, in Indian time."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(ZoneInfo(TIMEZONE))


def show_time(value: datetime | str | None) -> str:
    moment = as_datetime(value)
    return f"{moment:%H:%M}" if moment else ""


def show_moment(value: datetime | str | None) -> str:
    moment = as_datetime(value)
    return f"{moment.day} {moment:%B}, {moment:%H:%M}" if moment else ""


def plain(value: object) -> str | None:
    """Write a stored value such as ``cooling_issue`` in words. Missing stays missing."""
    return theme.humanise(value) if value else None


def details_text(details: Mapping[str, Any] | None) -> str | None:
    """The repair details in one line, with only what the customer really said."""
    if not details:
        return None
    problem = str(details.get("problem") or "").replace("_", " ")
    landmark, slot = details.get("landmark"), details.get("preferred_slot")
    parts = [
        details.get("appliance"),
        problem,
        f"near {landmark}" if landmark else None,
        f"wants {theme.slot_label(str(slot).replace('_', ' '))}" if slot else None,
    ]
    return plain(", ".join(part for part in parts if part))


def turns(transcript: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """Turn stored transcript lines into the form the call components use."""
    return [
        {
            "role": line.get("speaker"),
            "text": line.get("text"),
            "type": line.get("input_type") or "speech",
            "time": show_time(line.get("at")),
        }
        for line in transcript or []
    ]


def steps(logs: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    """Turn execution logs into the form the timeline uses."""
    return [{**log, "state": log.get("status")} for log in logs or []]


# --------------------------------------------------------------------------- errors


def safe[**P](draw: Callable[P, None]) -> Callable[P, None]:
    """Show a message instead of a traceback when a page or a live part fails."""

    @wraps(draw)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> None:
        try:
            draw(*args, **kwargs)
        except (DatabaseUnavailableError, ConfigError) as error:
            c.banner("error", "This part could not be loaded", str(error))
        except Exception:
            # The details can hold customer text, so they go to the log and not to the page.
            logger.exception("A page failed")
            c.banner(
                "error",
                "Something went wrong here",
                "Reload the page. If it happens again, the terminal shows the cause.",
            )

    return wrapped


# --------------------------------------------------------------------------- page frame


def start_page(
    title: str,
    description: str,
    *,
    needs_database: bool = True,
    uses_ai: bool = False,
) -> SystemStatus:
    """Draw the header and any warnings. Stops the page if it cannot work without PostgreSQL."""
    system = status.get_status()
    day = show_date(system.service_date) if system.postgres.ok else "Not known"
    c.page_header(title, description, [("Visits for", day)])
    _show_message()
    _banners(system, uses_ai)
    if needs_database and not system.postgres.ok:
        c.empty_state(
            "Nothing to show yet",
            "This page fills in by itself when PostgreSQL is connected again.",
        )
        st.stop()
    return system


def _banners(system: SystemStatus, uses_ai: bool) -> None:
    if not system.postgres.ok:
        c.banner("error", "PostgreSQL is not connected", system.postgres.message)
    if not system.mongo.ok:
        c.banner(
            "warning",
            "MongoDB is not connected",
            system.mongo.message
            + (
                " Calls still work. Their records wait in PostgreSQL and are sent later."
                if system.postgres.ok
                else ""
            ),
        )
    if system.is_out_of_date:
        if system.service_date is None:
            c.banner("warning", "No visits are loaded", "Reset the demo data to load ten visits.")
        else:
            c.banner(
                "warning",
                f"These visits are for {show_date(system.service_date)}, not tomorrow",
                f"Reset the demo data to move them to {show_date(system.expected_date)}.",
            )
    if uses_ai and not system.google_ready:
        c.banner(
            "warning",
            "The Gemini key is missing",
            "Add GOOGLE_API_KEY to .env and restart. Until then keys still work, but a spoken "
            "or typed reply goes to a person.",
        )
    if uses_ai and not system.tracing_on:
        c.banner(
            "info",
            "Tracing is off",
            f"Calls work without it. {system.tracing_problem}"
            if system.tracing_problem
            else "Calls work without it. To record them, set LANGSMITH_API_KEY and "
            "LANGSMITH_TRACING.",
        )
    elif uses_ai:
        c.banner(
            "success",
            "Tracing is on",
            f"Runs are saved in LangSmith under {system.tracing_destination}.",
        )
    if not (system.postgres.ok and system.mongo.ok):
        _watch(system.postgres.ok, system.mongo.ok)


@st.fragment(run_every=WATCH_SECONDS)
def _watch(postgres_ok: bool, mongo_ok: bool) -> None:
    """While a database is down, look again now and then and reload when that changes."""
    system = status.get_status()
    if (system.postgres.ok, system.mongo.ok) != (postgres_ok, mongo_ok):
        st.rerun()
    if st.button("Check again", key="check-again"):
        status.check_now()
        st.rerun()


# --------------------------------------------------------------------------- messages


def say(level: c.BannerLevel, title: str, body: str = "") -> None:
    """Keep a message for the next run, because an action usually redraws the page."""
    st.session_state["message"] = (level, title, body)


def _show_message() -> None:
    message = st.session_state.pop("message", None)
    if message:
        c.banner(*message)


# --------------------------------------------------------------------------- sidebar


def sidebar() -> None:
    """Connections and the reset action, on every page."""
    system = status.get_status()
    with st.sidebar, st.container(key="side-tools"):
        c.status_list(
            [
                ("PostgreSQL", "system", "connected" if system.postgres.ok else "down"),
                ("MongoDB", "system", "connected" if system.mongo.ok else "down"),
                ("Gemini", "system", "ready" if system.google_ready else "no_key"),
                ("Tracing", "system", "on" if system.tracing_on else "off"),
            ],
            "Connections",
        )
        if st.button("Reset demo data", key="reset-open", width="stretch"):
            _confirm_reset()


@st.dialog("Reset demo data?")
def _confirm_reset() -> None:
    from app.simulation import batch  # Slow to load, so only when it is needed.

    st.write(
        "This deletes every call, case and change, and loads the ten visits and four waiting "
        "customers again for tomorrow. It cannot be undone."
    )
    if batch.batch_status().running:
        c.banner("info", "Calls are running", "Wait until all calls have finished, then reset.")
        return
    with st.container(horizontal=True):
        confirmed = st.button("Delete and reset", type="primary", key="reset-confirm")
        if st.button("Keep the data", key="reset-cancel"):
            st.rerun()
    if confirmed:
        reset_now()


def reset_now() -> None:
    """Reset, forget what this browser had open, and redraw."""
    from app.simulation import batch

    try:
        with st.spinner("Loading the visits again"):
            batch.reset_demo()
    except (DatabaseUnavailableError, ConfigError) as error:
        c.banner("error", "Nothing was reset", str(error))
        return
    except RuntimeError:
        c.banner("info", "Calls are running", "Wait until all calls have finished, then reset.")
        return
    status.check_now()
    forget_call()
    say("success", "The demo data was reset", "Ten visits are waiting for their call.")
    st.rerun()


def forget_call() -> None:
    st.session_state.pop("call_id", None)
    if "call" in st.query_params:
        del st.query_params["call"]
