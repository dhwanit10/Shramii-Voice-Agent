"""Shared building blocks for every page of the console.

Each function takes plain dicts and lists and draws one thing. Nothing here talks to
a database or imports from ``app``. All dynamic text goes through ``_text`` or
``_attr`` before it enters HTML, because customer words are untrusted.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping, Sequence
from html import escape
from typing import Any, Literal

import plotly.graph_objects as go
import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from ui import theme

Row = Mapping[str, Any]
BannerLevel = Literal["info", "success", "warning", "error"]

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_JSON_TOKEN = re.compile(
    r'(?P<k>"(?:\\.|[^"\\])*")(?=\s*:)'
    r'|(?P<s>"(?:\\.|[^"\\])*")'
    r"|(?P<z>\b(?:null|true|false)\b)"
    r"|(?P<n>-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)"
)
_NOT_GIVEN = '<span class="sh-quiet">Not given</span>'


# --------------------------------------------------------------------------- helpers


def _attr(value: object) -> str:
    """Escape a value for use inside a quoted HTML attribute."""
    return escape(str(value if value is not None else ""), quote=True)


def _text(value: object, missing: str = "") -> str:
    """Escape a value for display. Hindi text is marked so it gets taller lines."""
    text = "" if value is None else str(value).strip()
    if not text:
        return missing
    safe = escape(text, quote=True)
    return f'<span lang="hi">{safe}</span>' if _DEVANAGARI.search(text) else safe


def _tone(kind: str, value: object) -> str:
    return f"sh-t-{theme.style_for(kind, value).tone}"


def _facts(pairs: Sequence[tuple[str, object]]) -> str:
    rows = "".join(f"<dt>{_text(k)}</dt><dd>{_text(v, _NOT_GIVEN)}</dd>" for k, v in pairs)
    return f'<dl class="sh-facts">{rows}</dl>'


def _json_html(data: object, height: int = 360) -> str:
    raw = (
        data
        if isinstance(data, str)
        else json.dumps(data, indent=2, ensure_ascii=False, default=str)
    )
    parts: list[str] = []
    end = 0
    for match in _JSON_TOKEN.finditer(raw):
        parts.append(escape(raw[end : match.start()]))
        parts.append(f'<span class="{match.lastgroup}">{escape(match.group())}</span>')
        end = match.end()
    parts.append(escape(raw[end:]))
    return f'<pre class="sh-json" tabindex="0" style="--h:{int(height)}px">{"".join(parts)}</pre>'


def chip_html(kind: theme.Kind, value: object, *, solid: bool = False) -> str:
    """HTML for one chip, for use inside other markup. The label is already escaped."""
    style = theme.style_for(kind, value)
    extra = " sh-solid" if solid else ""
    return f'<span class="sh-chip sh-t-{style.tone}{extra}">{escape(style.label)}</span>'


# --------------------------------------------------------------------------- headers


def brand(name: str, note: str = "") -> None:
    """Company name at the top of the sidebar, above the page list. Call once per run."""
    small = f"<small>{_text(note)}</small>" if note else ""
    st.sidebar.container(key="brand").html(f'<div class="sh-brand">{_text(name)}{small}</div>')


def page_header(title: str, description: str = "", facts: Sequence[tuple[str, str]] = ()) -> None:
    """Page title, one sentence, and a few facts on the right such as the service date."""
    about = f"<p>{_text(description)}</p>" if description else ""
    side = "".join(f"<div><dt>{_text(k)}</dt><dd>{_text(v)}</dd></div>" for k, v in facts)
    side = f"<dl>{side}</dl>" if side else ""
    st.html(f'<header class="sh-head"><div><h1>{_text(title)}</h1>{about}</div>{side}</header>')


def section(title: str, note: str = "") -> None:
    """Heading for a part of a page."""
    about = f"<p>{_text(note)}</p>" if note else ""
    st.html(f'<div class="sh-section"><h2>{_text(title)}</h2>{about}</div>')


# --------------------------------------------------------------------------- figures


def _kpi_html(item: Row) -> str:
    tone = str(item.get("tone") or "")
    cls = f" sh-t-{tone}" if tone in theme.TONES else ""
    value = item.get("value")
    figure = _text(value if value is not None else "\u2013")
    note = f'<dd class="sh-note">{_text(item["note"])}</dd>' if item.get("note") else ""
    return (
        f'<div class="sh-kpi{cls}"><dt>{_text(item.get("label"))}</dt>'
        f'<dd class="sh-fig">{figure}</dd>{note}</div>'
    )


def kpi_row(items: Sequence[Row]) -> None:
    """Figures in one ruled strip. Each item: label, value, optional note and tone."""
    if not items:
        return
    cells = "".join(_kpi_html(item) for item in items)
    st.html(
        f'<div class="sh-kpis"><dl class="sh-panel" style="--n:{len(items)}">{cells}</dl></div>'
    )


def kpi_card(label: str, value: object, note: str = "", tone: str | None = None) -> None:
    """One figure on its own. ``tone`` is a name from ``theme.TONES``."""
    kpi_row([{"label": label, "value": value, "note": note, "tone": tone}])


# --------------------------------------------------------------------------- chips


def status_chip(value: object, kind: theme.Kind = "visit") -> None:
    """A labelled status. ``kind`` picks the list: a name in ``theme.STYLES``."""
    st.html(chip_html(kind, value), width="content")


def priority_chip(value: object) -> None:
    """A labelled priority. Urgent is solid red so it stands out in a long queue."""
    st.html(chip_html("priority", value, solid=value == "urgent"), width="content")


# --------------------------------------------------------------------------- customer


def customer_card(customer: Row) -> None:
    """The customer and tomorrow's appointment, drawn as a job ticket.

    Keys: customer_id, name, phone, language, status, needs_human, do_not_call, slot,
    service_date, technician, appliance, problem, address, landmark. Missing is fine.
    """
    chips = [chip_html("visit", customer["status"])] if customer.get("status") else []
    if customer.get("needs_human"):
        chips.append('<span class="sh-chip sh-t-orange">Needs a person</span>')
    if customer.get("do_not_call"):
        chips.append('<span class="sh-chip sh-t-ink">Do not call</span>')
    who = [customer.get(k) for k in ("customer_id", "phone", "language") if customer.get(k)]
    slot = theme.slot_label(customer.get("slot"))
    when = f"<strong>{_text(slot)}</strong>" if slot else "<strong>No time booked</strong>"
    extra = "".join(
        f"<span>{_text(customer[k])}</span>"
        for k in ("service_date", "technician")
        if customer.get(k)
    )
    facts = _facts(
        [
            ("Appliance", customer.get("appliance")),
            ("Problem", customer.get("problem")),
            ("Address", customer.get("address")),
            ("Landmark", customer.get("landmark")),
        ]
    )
    st.html(
        f'<article class="sh-ticket sh-customer {_tone("visit", customer.get("status"))}">'
        f"<header><h3>{_text(customer.get('name'), 'Unknown customer')}</h3>"
        f"<p>{', '.join(_text(w) for w in who)}</p>"
        f'<div class="sh-chips">{"".join(chips)}</div></header>'
        f'<div class="sh-appt">{when}{extra}</div>{facts}</article>'
    )


# --------------------------------------------------------------------------- call


def _turn_html(turn: Row) -> str:
    kind = str(turn.get("type") or "speech")
    body = turn.get("text") if turn.get("text") is not None else turn.get("value")
    time = _text(turn.get("time"))
    role = turn.get("role")
    if role == "system" or kind in ("no_answer", "hangup"):
        label = _text(body) or _text(theme.INPUT_LABELS.get(kind, "Event"))
        return f'<li class="sh-event">{label}{f", {time}" if time else ""}</li>'
    if role == "customer":
        said = (
            f'Pressed <span class="sh-key">{_text(body)}</span>' if kind == "dtmf" else _text(body)
        )
        return (
            f'<li class="sh-turn me"><p>{said}</p>'
            f"<span>Customer{f' at {time}' if time else ''}</span></li>"
        )
    return (
        f'<li class="sh-turn"><p>{_text(body)}</p>'
        f"<span>Agent{f' at {time}' if time else ''}</span></li>"
    )


def call_transcript(
    turns: Sequence[Row], caller: str = "", state: str = "", live: bool = False, height: int = 440
) -> None:
    """The call as a conversation, newest line in view.

    Each turn: ``role`` (agent, customer, system), ``text``, and optionally ``type``
    (dtmf, speech, no_answer, hangup), ``value`` and ``time``.
    """
    if turns:
        lines = "".join(_turn_html(turn) for turn in turns)
    else:
        lines = '<li class="sh-event">Start the call to see the conversation here.</li>'
    on = " on" if live else ""
    status = f'<span class="sh-live{on}">{_text(state)}</span>' if state else ""
    st.html(
        f'<section class="sh-panel sh-call" aria-label="Call transcript">'
        f"<header><div><strong>{_text(caller, 'No call yet')}</strong></div>{status}</header>"
        f'<div class="sh-scroll" tabindex="0" style="--h:{int(height)}px">'
        f'<ol class="sh-turns">{lines}</ol></div></section>'
    )


def dialler(
    key: str = "main",
    disabled: bool = False,
    hints: Mapping[str, str] | None = None,
    on_press: Callable[[str], None] | None = None,
) -> str | None:
    """A phone keypad made of real buttons. Returns the key pressed in this run, or None.

    ``hints`` are the small words under the digits. Button keys are ``dial-<key>-<digit>``,
    with ``star`` and ``hash`` for the last two. ``on_press`` gets the digit before the page
    is drawn again.
    """
    words = {"1": "Confirm", "2": "Cancel", "3": "Reschedule"} if hints is None else hints
    names = {"*": "star", "#": "hash"}
    pressed: str | None = None
    with st.container(key=f"dialler-{key}"):
        for digit in "123456789*0#":
            shown = f"\\{digit}" if digit in names else digit
            label = f"**{shown}** {words[digit]}" if words.get(digit) else f"**{shown}**"
            button_key = f"dial-{key}-{names.get(digit, digit)}"
            if st.button(
                label,
                key=button_key,
                disabled=disabled,
                width="stretch",
                on_click=on_press,
                args=(digit,) if on_press else None,
            ):
                pressed = digit
    return pressed


def speak(text: str, line_id: str) -> None:
    """Read one agent reply aloud with the browser's own voice.

    ``line_id`` names the reply, so a redraw of the page does not read it again. An empty text
    stops the voice. A browser without speech stays silent, and the page works as usual.
    """
    language = "hi-IN" if _DEVANAGARI.search(text) else "en-IN"
    # Escaping every "<" means customer words can never close the script element.
    data = json.dumps({"id": line_id, "text": text, "lang": language}).replace("<", "\\u003c")
    st.html(
        f"""<script>(() => {{ try {{
          const line = {data};
          if (window.shSpoken === line.id) return;
          window.shSpoken = line.id;
          speechSynthesis.cancel();
          if (!line.text) return;
          const words = new SpeechSynthesisUtterance(line.text);
          words.lang = line.lang;
          const voice = speechSynthesis.getVoices().find((v) => v.lang === line.lang);
          if (voice) words.voice = voice;
          speechSynthesis.speak(words);
        }} catch (error) {{ console.warn("Speech is not available", error); }} }})();</script>""",
        unsafe_allow_javascript=True,
    )


# --------------------------------------------------------------------------- schedule


def _place_html(place: Row | None, slot: str) -> str:
    when = f'<span class="sh-when">{_text(theme.slot_label(slot))}</span>'
    if place is None:
        return (
            f'<div role="cell" class="sh-ticket sh-place sh-free sh-t-slate">{when}'
            '<span class="sh-state">No record</span></div>'
        )
    state = str(place.get("state") or "held")
    if state == "free":
        return (
            f'<div role="cell" class="sh-ticket sh-place sh-free sh-t-slate">{when}'
            '<span class="sh-state">Free</span></div>'
        )
    review = state == "under_review"
    status = place.get("status") or state
    tone = _tone("place", state) if review else _tone("visit", status)
    if review:
        label = theme.PLACE_STATE["under_review"].label
    else:
        label = theme.style_for("visit" if place.get("status") else "place", status).label
        if place.get("needs_human"):
            label += ", needs a person"
    what = ", ".join(_text(place[k]) for k in ("customer_id", "appliance") if place.get(k))
    return (
        f'<div role="cell" class="sh-ticket sh-place{" sh-review" if review else ""} {tone}">{when}'
        f"<strong>{_text(place.get('customer_name'), 'Unknown customer')}</strong>"
        f'<span class="sh-what">{what}</span><span class="sh-state">{escape(label)}</span></div>'
    )


def slot_board(
    places: Sequence[Row],
    technicians: Sequence[str] | None = None,
    slots: Sequence[str] = theme.SLOTS,
) -> None:
    """Tomorrow at a glance: technicians down, time across.

    Each place: ``technician``, ``slot``, ``state`` (held, free, under_review), and for
    booked places ``customer_id``, ``customer_name``, ``appliance``, ``status``,
    ``needs_human``. A place that is not in the list shows "No record", never "Free".
    """
    names = list(technicians or dict.fromkeys(str(p.get("technician")) for p in places))
    if not names:
        empty_state("No schedule yet", "Load the demo data to see tomorrow's places.")
        return
    found = {(str(p.get("technician")), str(p.get("slot"))): p for p in places}
    morning = [s for s in slots if s < "13:00"]
    later = [s for s in slots if s >= "13:00"]
    gap = '<span class="sh-lunch" aria-hidden="true"></span>'

    def head(slot: str) -> str:
        return f'<div role="columnheader">{_text(theme.slot_label(slot))}</div>'

    rows = [
        '<div role="row" class="sh-cols"><div role="columnheader">'
        '<span class="sh-sr">Technician</span></div>'
        f"{''.join(map(head, morning))}{gap}{''.join(map(head, later))}</div>"
    ]
    for name in names:
        mine = [found.get((name, s)) for s in slots]
        free = sum(1 for p in mine if p is not None and p.get("state") == "free")
        cells = [_place_html(found.get((name, s)), s) for s in morning]
        cells.append(gap)
        cells += [_place_html(found.get((name, s)), s) for s in later]
        note = f"{free} free" if free else "Fully booked"
        if any(p is None for p in mine):
            note = "Incomplete record"
        rows.append(
            f'<div role="row"><div role="rowheader">{_text(name)}<small>{note}</small></div>'
            f"{''.join(cells)}</div>"
        )
    st.html(
        '<div class="sh-board"><div role="table" aria-label="Places by technician and time" '
        f'style="--am:{len(morning)};--pm:{len(later)}">{"".join(rows)}</div></div>'
    )


# --------------------------------------------------------------------------- handoff


def _lines_html(transcript: Sequence[Row] | str | None) -> str:
    if not transcript:
        return '<p class="sh-quiet">No transcript was saved for this case.</p>'
    if isinstance(transcript, str):
        return f'<ol class="sh-lines"><li><b>Call</b><span>{_text(transcript)}</span></li></ol>'
    who = {"agent": "Agent", "customer": "Customer"}
    rows = []
    for turn in transcript:
        kind = str(turn.get("type") or "speech")
        body = turn.get("text") if turn.get("text") is not None else turn.get("value")
        if kind == "dtmf":
            body = f"Pressed {body}"
        elif not body:
            body = theme.INPUT_LABELS.get(kind, "")
        name = who.get(str(turn.get("role")), "Event")
        rows.append(f"<li><b>{name}</b><span>{_text(body)}</span></li>")
    return f'<ol class="sh-lines">{"".join(rows)}</ol>'


def handoff_card(case: Row, key: str) -> DeltaGenerator:
    """One case that needs a person. Returns its container, so buttons can go inside it.

    Keys: customer_id, customer_name, appliance, problem, priority, reason, transcript
    (turns or text), recommended_action, created_at, status, assigned_to, sync_pending.
    """
    box = st.container(key=f"case-{key}")
    urgent = case.get("priority") == "urgent"
    chips = [
        chip_html("priority", case.get("priority") or "normal", solid=urgent),
        chip_html("case", case.get("status") or "pending"),
    ]
    if case.get("sync_pending"):
        chips.append(chip_html("sync", "pending"))
    about = ", ".join(
        _text(case[k]) for k in ("customer_id", "appliance", "problem") if case.get(k)
    )
    created = _text(case.get("created_at"))
    owner = _text(case.get("assigned_to"))
    small = " ".join(
        part
        for part in (
            f"Created {created}." if created else "",
            f"Assigned to {owner}." if owner else "",
        )
        if part
    )
    box.html(
        f'<article class="sh-case"><header><div>'
        f"<h3>{_text(case.get('customer_name'), 'Unknown customer')}</h3><p>{about}</p></div>"
        f'<div class="sh-chips">{"".join(chips)}</div></header>'
        '<dl class="sh-why">'
        f'<div><dt>Why it needs a person</dt><dd class="sh-strong">'
        f"{_text(case.get('reason'), _NOT_GIVEN)}</dd></div>"
        f"<div><dt>What to do next</dt><dd>"
        f"{_text(case.get('recommended_action'), _NOT_GIVEN)}</dd></div></dl>"
        f'<p class="sh-quiet">{small}</p>'
        '<details class="sh-more"><summary>Read the call</summary>'
        f"{_lines_html(case.get('transcript'))}</details></article>"
    )
    return box


# --------------------------------------------------------------------------- execution


def _duration(value: object) -> str:
    if not isinstance(value, (int, float)):
        return ""
    return f"{value / 1000:.1f} s" if value >= 1000 else f"{value:.0f} ms"


def execution_timeline(steps: Sequence[Row]) -> None:
    """Graph steps in the order they ran. Failed steps start open.

    Each step: ``node``, ``state`` (done, running, waiting, skipped, failed), and
    optionally ``duration_ms``, ``note``, ``input``, ``output``, ``state_change``, ``error``.
    """
    if not steps:
        empty_state("Nothing has run yet", "Start a call to see each step the agents take.")
        return
    rows = []
    for step in steps:
        node = str(step.get("node") or "")
        state = str(step.get("state") or "done")
        style = theme.style_for("step", state)
        still_open = " sh-open" if state in ("running", "waiting", "skipped") else ""
        info = f'<span class="sh-info">{_text(step["note"])}</span>' if step.get("note") else ""
        head = (
            f'<span class="sh-name">{_text(theme.NODE_LABELS.get(node) or theme.humanise(node))}'
            f"<em>{escape(style.label)}</em></span>"
            f'<span class="sh-time">{_duration(step.get("duration_ms"))}</span>{info}'
        )
        error = f'<div class="sh-err">{_text(step["error"])}</div>' if step.get("error") else ""
        blocks = "".join(
            f"<div><h3>{title}</h3>{_json_html(step[name], 240)}</div>"
            for name, title in (
                ("input", "Input"),
                ("output", "Output"),
                ("state_change", "What changed"),
            )
            if step.get(name)
        )
        body = error + (f'<div class="sh-io">{blocks}</div>' if blocks else "")
        opened = " open" if step.get("error") else ""
        inner = (
            f"<details{opened}><summary>{head}</summary>{body}</details>"
            if body
            else f'<div class="sh-plain">{head}</div>'
        )
        rows.append(f'<li class="sh-step sh-t-{style.tone}{still_open}">{inner}</li>')
    st.html(f'<ol class="sh-panel sh-steps">{"".join(rows)}</ol>')


def info_panel(
    title: str,
    chips: Sequence[tuple[theme.Kind, object]] = (),
    body: object = "",
    facts: Sequence[tuple[str, object]] = (),
) -> None:
    """A titled panel: chips, then one sentence, then labelled facts. Used for a decision."""
    labels = "".join(
        chip_html(kind, value, solid=value == "urgent") for kind, value in chips if value
    )
    labels = f'<div class="sh-chips">{labels}</div>' if labels else ""
    text = f"<p>{_text(body)}</p>" if body else ""
    st.html(
        f'<section class="sh-panel sh-info-panel"><h3>{_text(title)}</h3>{labels}{text}'
        f"{_facts(facts) if facts else ''}</section>"
    )


def status_list(rows: Sequence[tuple[str, theme.Kind, object]], title: str = "") -> None:
    """Short labelled statuses, such as the connections in the sidebar."""
    head = f"<h2>{_text(title)}</h2>" if title else ""
    body = "".join(
        f"<dt>{_text(name)}</dt><dd>{chip_html(kind, value)}</dd>" for name, kind, value in rows
    )
    st.html(f'<div class="sh-status-list">{head}<dl>{body}</dl></div>')


def json_panel(data: object, title: str = "", height: int = 360) -> None:
    """Structured data, coloured and readable, with Hindi kept as written."""
    head = f"<h3>{_text(title)}</h3>" if title else ""
    st.html(f'<div class="sh-panel sh-jsonbox">{head}{_json_html(data, height)}</div>')


def source_list(sources: Sequence[Row], threshold: float | None = None) -> None:
    """Documents found for a question, with how well each one matches.

    Each source: ``title``, ``score`` (0 to 1, higher is closer), and optionally
    ``source`` (file or item ID) and ``text``. ``threshold`` marks the relevance limit.
    """
    if not sources:
        empty_state("No documents found", "The question was not matched to any saved answer.")
        return
    rows = []
    for item in sources:
        score = float(item.get("score") or 0)
        width = max(0.0, min(1.0, score)) * 100
        low = threshold is not None and score < threshold
        tick = "" if threshold is None else f'<u style="left:{threshold * 100:.1f}%"></u>'
        verdict = "" if threshold is None else ("Below the limit" if low else "Relevant")
        origin = f"<small>{_text(item['source'])}</small>" if item.get("source") else ""
        body = f"<p>{_text(item['text'])}</p>" if item.get("text") else ""
        rows.append(
            f'<li><div class="sh-src"><div><strong>{_text(item.get("title"), "Untitled")}</strong>'
            f'{origin}</div>{body}<div class="sh-score"><b>{score:.2f}</b> {verdict}'
            f'<div class="sh-meter{" sh-low" if low else ""}">'
            f'<i style="width:{width:.1f}%"></i>{tick}</div></div></div></li>'
        )
    st.html(f'<ol class="sh-panel sh-sources">{"".join(rows)}</ol>')


# --------------------------------------------------------------------------- messages

_BANNER_TONE: dict[str, str] = {
    "info": "blue",
    "success": "green",
    "warning": "yellow",
    "error": "red",
}


def banner(level: BannerLevel, title: str, body: str = "") -> None:
    """A message across the page: what happened, then what to do about it."""
    tone = _BANNER_TONE[level]
    more = f"<p>{_text(body)}</p>" if body else ""
    st.html(
        f'<div class="sh-banner sh-t-{tone}" role="{"alert" if level == "error" else "status"}">'
        f'<i class="sh-i-{level}" aria-hidden="true"></i>'
        f"<div><strong>{_text(title)}</strong>{more}</div></div>"
    )


def empty_state(title: str, body: str = "") -> None:
    """Shown where data will appear. Say what will be here and how to get it."""
    more = f"<p>{_text(body)}</p>" if body else ""
    st.html(f'<div class="sh-empty"><strong>{_text(title)}</strong>{more}</div>')


# --------------------------------------------------------------------------- table


def data_table(
    rows: Sequence[Row],
    columns: Mapping[str, str],
    kinds: Mapping[str, theme.Kind] | None = None,
    missing: str = "Not given",
) -> None:
    """A read-only table. ``columns`` maps row key to heading; ``kinds`` turns keys into chips."""
    if not rows:
        empty_state("Nothing to show", "No rows match. Change the filters or load data.")
        return
    chips = kinds or {}
    blank = f'<span class="sh-quiet">{_text(missing)}</span>'

    def cell(row: Row, name: str) -> str:
        value = row.get(name)
        if name in chips and value:
            return chip_html(chips[name], value, solid=value == "urgent")
        if isinstance(value, bool):
            return "Yes" if value else "No"
        return _text(theme.slot_label(value) if name == "slot" else value, blank)

    def size(row: Row, name: str) -> str:
        if name == "slot":
            return ' class="sh-nowrap"'
        return ' class="sh-long"' if len(str(row.get(name) or "")) > 48 else ""

    head = "".join(f'<th scope="col">{_text(title)}</th>' for title in columns.values())
    body = "".join(
        f"<tr>{''.join(f'<td{size(row, name)}>{cell(row, name)}</td>' for name in columns)}</tr>"
        for row in rows
    )
    st.html(
        '<div class="sh-panel sh-tablewrap" tabindex="0"><table class="sh-table">'
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"
    )


# --------------------------------------------------------------------------- charts


def _chart(figure: go.Figure, title: str, note: str, summary: str, key: str) -> None:
    about = f"<p>{_text(note)}</p>" if note else ""
    st.html(
        f'<div class="sh-chart"><h3>{_text(title)}</h3>{about}'
        f'<p class="sh-sr">{_text(summary)}</p></div>'
    )
    figure.update_layout(template=theme.plotly_template())
    st.plotly_chart(figure, theme=None, key=key, config={"displayModeBar": False})


def call_outcomes_chart(
    counts: Mapping[str, int], title: str = "Call outcomes", note: str = "", key: str = "outcomes"
) -> None:
    """How calls ended. ``counts`` maps a decision code to a number.

    Every outcome keeps its row even at zero, so bars do not jump during a live refresh.
    """
    if not any(counts.values()):
        empty_state("No calls yet", "Call a customer or run all calls to see the outcomes.")
        return
    codes = [*theme.DECISION, *(c for c in counts if c not in theme.DECISION)]
    styles = [theme.style_for("decision", c) for c in codes]
    labels = [escape(s.label) for s in styles]
    values = [int(counts.get(c, 0)) for c in codes]
    figure = go.Figure(
        go.Bar(
            x=values,
            y=labels,
            orientation="h",
            marker={"color": [theme.TONES[s.tone].mark for s in styles], "cornerradius": 0},
            width=0.62,
            text=values,
            textposition="outside",
            textfont={"size": 15, "color": theme.TOKENS["ink"]},
            cliponaxis=False,
            constraintext="none",
            hovertemplate="%{y}: %{x}<extra></extra>",
        )
    )
    figure.update_layout(height=30 * len(codes) + 16, showlegend=False)
    figure.update_xaxes(visible=False, range=[0, max(values) * 1.12], fixedrange=True)
    figure.update_yaxes(autorange="reversed", showgrid=False, fixedrange=True, ticks="")
    summary = ", ".join(f"{s.label} {v}" for s, v in zip(styles, values, strict=True))
    _chart(figure, title, note, summary, key)


def technician_workload_chart(
    rows: Sequence[Row],
    title: str = "Technician workload",
    note: str = "",
    key: str = "workload",
) -> None:
    """Places per technician. Each row: ``technician``, ``held``, ``under_review``, ``free``."""
    if not rows:
        empty_state("No technicians yet", "Load the demo data to see how the day is shared.")
        return
    names = [escape(str(r.get("technician") or "Unknown")) for r in rows]
    colours = {
        "held": theme.TONES["blue"].mark,
        "under_review": theme.TONES["orange"].text,  # dark enough for white figures
        "free": theme.TOKENS["line"],
    }
    figure = go.Figure()
    for state, colour in colours.items():
        values = [int(r.get(state) or 0) for r in rows]
        label = theme.PLACE_STATE[state].label
        figure.add_bar(
            x=values,
            y=names,
            name=label,
            orientation="h",
            width=0.42,
            marker={"color": colour, "line": {"width": 2, "color": theme.TOKENS["page"]}},
            text=[v or "" for v in values],
            textposition="inside",
            insidetextanchor="middle",
            textangle=0,
            constraintext="none",
            textfont={"size": 14, "color": theme.TOKENS["ink"] if state == "free" else "#FFFFFF"},
            hovertemplate=f"%{{y}}, {label.lower()}: %{{x}}<extra></extra>",
        )
    figure.update_layout(barmode="stack", height=56 * len(rows) + 44, margin={"t": 32})
    figure.update_xaxes(visible=False, fixedrange=True)
    figure.update_yaxes(autorange="reversed", showgrid=False, fixedrange=True, ticks="")
    summary = "; ".join(
        f"{r.get('technician')}: "
        + ", ".join(f"{int(r.get(s) or 0)} {theme.PLACE_STATE[s].label.lower()}" for s in colours)
        for r in rows
    )
    _chart(figure, title, note, summary, key)
