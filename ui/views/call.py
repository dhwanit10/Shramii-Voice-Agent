"""Call a customer: play the customer's side of one call.

Only the call's ID is kept in the browser session and in the address. The call itself is saved
by the workflow, so reloading the page continues it.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Literal

import streamlit as st

from app.config import ConfigError
from app.db.common import DatabaseUnavailableError
from app.schemas import CustomerInput, InputType
from app.services import queries, voice
from app.simulation import batch, runner
from ui import components as c
from ui import shared, theme

logger = logging.getLogger(__name__)

SAME_INPUT_SECONDS = 0.8  # The same input again this quickly is a double click.

EXAMPLES = [
    "It makes a loud noise when it starts. We live near the city library.",
    "चालू करते ही बहुत आवाज़ आती है। घर सिटी लाइब्रेरी के पास है।",
    "Could the technician come in the evening instead?",
    "क्या मुझे पुराना बिल दिखाना होगा?",
]


# --------------------------------------------------------------------------- one job at a time


@dataclass
class Job:
    """One slow action. It runs exactly once, even if the page is redrawn while it runs."""

    kind: Literal["start", "input", "voice"]
    work: Callable[[], Any]
    turn: dict[str, Any] | None = None  # What the customer just did, shown while waiting
    result: Any = None
    error: str = ""
    done: bool = False
    lock: Lock = field(default_factory=Lock)

    def run(self) -> None:
        with self.lock:  # A second redraw waits here and then finds the job done.
            if self.done:
                return
            try:
                self.result = self.work()
            except (DatabaseUnavailableError, ConfigError, voice.VoiceError) as error:
                self.error = str(error)
            except Exception:
                logger.exception("The %s job failed", self.kind)
                self.error = "The terminal shows the cause. Nothing else was changed here."
            self.done = True


def _queue(job: Job) -> None:
    if st.session_state.get("job") is None:
        st.session_state["job"] = job


def _start(customer_id: str) -> None:
    _queue(Job("start", lambda: runner.start_call(customer_id)))


def _send(kind: InputType, value: str | None = None) -> None:
    """Queue one customer action. A second click of the same button is ignored."""
    call_id = st.session_state.get("call_id")
    now, last = time.monotonic(), st.session_state.get("last_input")
    if not call_id or (last and last[0] == (kind, value) and now - last[1] < SAME_INPUT_SECONDS):
        return
    if st.session_state.get("job") is not None:
        return
    st.session_state["last_input"] = ((kind, value), now)
    entry = CustomerInput(type=kind, value=value)
    turn = {"role": "customer", "type": kind.value, "text": value}
    _queue(Job("input", lambda: runner.send_input(call_id, entry), turn))


def _press(digit: str) -> None:
    _send(InputType.DTMF, digit)


def _send_text() -> None:
    text = str(st.session_state.get("reply") or "").strip()
    if not text:
        st.session_state["reply-hint"] = "Type a reply first."
        return
    _send(InputType.SPEECH, text)
    if st.session_state.get("job") is not None:
        st.session_state["reply"] = ""


def _fill(text: str) -> None:
    st.session_state["reply"] = text


def _transcribe(key: str) -> None:
    recording = st.session_state.get(key)
    if recording is not None:
        audio, mime_type = recording.getvalue(), recording.type or "audio/wav"
        _queue(Job("voice", lambda: voice.transcribe(audio, mime_type)))


def _finish_job() -> str:
    """Use the result of a finished job. Returns a message if it failed."""
    job: Job | None = st.session_state.get("job")
    if job is None or not job.done:
        return ""
    st.session_state["job"] = None
    if job.error:
        if job.kind == "input" and job.turn and job.turn["type"] == "speech":
            st.session_state["reply"] = job.turn["text"]  # So nothing has to be typed again.
        return job.error
    if job.kind == "start":
        st.session_state["call_id"] = job.result.call_id
    elif job.kind == "voice":
        st.session_state["reply"] = job.result
        st.session_state["recordings"] = st.session_state.get("recordings", 0) + 1
    return ""


# --------------------------------------------------------------------------- page


def render() -> None:
    problem = _finish_job()
    system = shared.start_page(
        "Call a customer",
        "Play the customer's side: press a key or type what they say.",
        uses_ai=True,
    )
    view = _open_call()
    job: Job | None = st.session_state.get("job")
    customers = {row["customer_id"]: row for row in queries.list_customers() if row["visit_id"]}
    if not customers:
        c.empty_state("No visits to call about", "Reset the demo data to load ten visits.")
        return

    locked = job is not None or view is None or view.finished
    left, middle, right = st.columns([1.05, 1.25, 1], gap="medium")
    with left:
        customer = _choose_customer(customers, view, job)
    with middle:
        _conversation(view, customer, job, locked, problem, system.google_ready)
    with right:
        c.dialler("call", disabled=locked, on_press=_press)
        _results(view, job)
    if view is not None:
        c.section("How this call ran", "Open a step to see what went in and what came out.")
        c.execution_timeline(shared.steps(view.execution_logs))

    if job is not None:
        # Everything above is already on the screen, with its buttons off, while this waits.
        job.run()
        st.rerun()


def _open_call() -> runner.CallView | None:
    call_id = st.session_state.get("call_id") or st.query_params.get("call")
    if not call_id:
        return None
    view = runner.get_call(call_id)
    if view is None:
        shared.forget_call()
        c.banner(
            "info", "That call is no longer saved", "The demo data was reset. Start a new call."
        )
        return None
    st.session_state["call_id"] = call_id
    st.query_params["call"] = call_id
    return view


def _choose_customer(
    customers: dict[str, dict[str, Any]], view: runner.CallView | None, job: Job | None
) -> dict[str, Any]:
    on_call = view is not None and not view.finished
    if view is not None and view.customer_id in customers:
        st.session_state["customer"] = view.customer_id
    chosen = st.selectbox(
        "Customer",
        list(customers),
        format_func=lambda key: f"{customers[key]['customer']} ({key})",
        key="customer",
        disabled=on_call or job is not None,
        help="Hang up first to choose someone else." if on_call else None,
        on_change=shared.forget_call,
    )
    customer = customers[chosen]
    why_not = _why_not(customer)
    if why_not and not on_call:
        c.banner("info", "This customer cannot be called", why_not)
    st.button(
        "Call again" if view is not None and view.finished else "Start call",
        type="primary",
        key="start-call",
        disabled=on_call or job is not None or bool(why_not),
        on_click=_start,
        args=(chosen,),
        width="stretch",
    )
    c.customer_card(
        {
            **customer,
            "name": customer["customer"],
            "language": customer["preferred_language"],
            "service_date": shared.show_date(customer["service_date"]),
            "appliance": shared.plain(customer["appliance"]),
            "problem": shared.plain(customer["problem"]),
        }
    )
    return customer


def _why_not(customer: dict[str, Any]) -> str:
    if customer["do_not_call"]:
        return (
            "They asked for no more automated calls, so the system will not call them. "
            "Their visit has not changed. A person can still contact them."
        )
    if batch.batch_status().running:
        return "All customers are being called right now. Wait until that has finished."
    return ""


def _conversation(
    view: runner.CallView | None,
    customer: dict[str, Any],
    job: Job | None,
    locked: bool,
    problem: str,
    google_ready: bool,
) -> None:
    lines = shared.turns(view.transcript) if view else []
    if job is not None and job.turn:
        lines.append(job.turn)
    c.call_transcript(
        lines,
        customer["customer"] if view or job else "",
        _state(view, job),
        live=view is not None and not view.finished,
    )
    if problem:
        c.banner("error", "That did not work", problem)
    if view is not None and view.error:
        c.banner("warning", "A step had a problem", view.error)

    c.section("Customer's reply", _waiting_for(view, job))
    with st.form("reply-form", border=False):
        st.text_input(
            "What the customer says",
            key="reply",
            placeholder="Hindi or English, then Enter",
            max_chars=voice.MAX_TEXT_LENGTH,
            disabled=locked,
        )
        st.form_submit_button("Send reply", type="primary", on_click=_send_text, disabled=locked)
    hint = st.session_state.pop("reply-hint", "")
    if hint:
        c.banner("info", hint)
    with st.container(horizontal=True):
        st.button(
            "No answer",
            key="no-answer",
            disabled=locked,
            on_click=_send,
            args=(InputType.NO_ANSWER,),
        )
        st.button(
            "Hang up", key="hang-up", disabled=locked, on_click=_send, args=(InputType.HANGUP,)
        )
    _voice(view, locked, google_ready)
    with st.expander("Example replies"):
        for index, text in enumerate(EXAMPLES):
            st.button(
                text,
                key=f"example-{index}",
                type="tertiary",
                disabled=locked,
                on_click=_fill,
                args=(text,),
            )


def _state(view: runner.CallView | None, job: Job | None) -> str:
    if job is not None:
        waiting = {"start": "Calling", "input": "Agent is replying", "voice": "Writing it down"}
        return waiting[job.kind]
    if view is None:
        return ""
    return "Call ended" if view.finished else "On the call"


def _waiting_for(view: runner.CallView | None, job: Job | None) -> str:
    if job is not None:
        return "One moment."
    if view is None:
        return "Start the call first."
    if view.finished:
        return "The call has ended."
    if view.awaiting == "offer" and view.offered_slots:
        return f"Offered: {' or '.join(theme.slot_label(slot) for slot in view.offered_slots)}."
    return {
        "menu": "The agent is waiting for 1, 2 or 3.",
        "details": "The agent asked about the repair.",
        "choice": "The agent asked: cancel, or another time?",
        "offer": "The agent offered other times.",
    }.get(view.awaiting or "", "The agent is waiting.")


def _voice(view: runner.CallView | None, locked: bool, google_ready: bool) -> None:
    """Optional microphone and spoken replies. Typing never depends on them."""
    with st.container(horizontal=True):
        microphone = st.toggle(
            "Use the microphone",
            key="microphone",
            disabled=not google_ready,
            help="Gemini writes down the recording. You can correct the text before sending it.",
        )
        aloud = st.toggle(
            "Read replies aloud",
            key="aloud",
            help="Uses this browser's own voice. Hindi needs a Hindi voice on this computer.",
        )
    if microphone:
        key = f"recording-{st.session_state.get('recordings', 0)}"
        st.audio_input(
            "Record the customer's reply",
            key=key,
            disabled=locked,
            on_change=_transcribe,
            args=(key,),
        )
    if aloud and view is not None:
        said = _latest_reply(view.transcript)
        c.speak(said, f"{view.call_id}-{len(view.transcript)}")
    elif st.session_state.get("was-aloud"):
        c.speak("", "off")
    st.session_state["was-aloud"] = aloud


def _latest_reply(transcript: list[dict[str, Any]]) -> str:
    """Everything the agent said after the customer's last turn."""
    said: list[str] = []
    for line in reversed(transcript):
        if line["speaker"] != "agent":
            break
        said.insert(0, str(line["text"]))
    return " ".join(said)


def _results(view: runner.CallView | None, job: Job | None) -> None:
    """The current step, the decision with its reason, and the extracted JSON."""
    if view is None:
        c.info_panel("Decision", body="Appears when the agent has decided.")
        return
    node = theme.NODE_LABELS.get(view.current_node or "") or shared.plain(view.current_node)
    failed = bool(view.execution_logs) and view.execution_logs[-1]["status"] == "failed"
    working = job is not None and job.kind != "voice"
    state = "running" if working else "failed" if failed else "done" if view.finished else "waiting"
    step = "The agents are working" if working else "Call finished" if view.finished else node
    c.info_panel("Current step", [("step", state)], step)
    if view.decision:
        handover = "Needed. See Cases for a person." if view.needs_human else "Not needed"
        c.info_panel(
            "Decision",
            [("decision", view.decision["decision"]), ("priority", view.decision["priority"])],
            view.decision["reason"],
            [("Person", handover)] if view.finished else [],
        )
    else:
        c.info_panel("Decision", body="The agent has not decided yet.")
    if view.details:
        c.json_panel(view.details, "Repair details")
    else:
        c.info_panel("Repair details", body="The customer has not given any yet.")
