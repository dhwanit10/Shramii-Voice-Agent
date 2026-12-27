"""Cases for a person: assign a case, then decide what happens to the visit."""

from __future__ import annotations

from typing import Any

import streamlit as st

from app.schemas import HandoffStatus
from app.services import handoffs, scheduling, status
from app.services.handoffs import HandoffResult
from app.services.scheduling import ResultCode, ReviewAction
from ui import components as c
from ui import shared, theme

VIEWS: dict[str, tuple[HandoffStatus, ...]] = {
    "Open": (HandoffStatus.PENDING, HandoffStatus.ASSIGNED),
    "Waiting for a person": (HandoffStatus.PENDING,),
    "Assigned": (HandoffStatus.ASSIGNED,),
    "Resolved": (HandoffStatus.RESOLVED,),
    "All": tuple(HandoffStatus),
}

ACTIONS = {
    ReviewAction.CONFIRM: "Keep the booked time",
    ReviewAction.RESCHEDULE: "Move to a new time",
    ReviewAction.CANCEL: "Cancel the visit",
}

RESOLVED = {
    ReviewAction.CONFIRM: "Kept the booked time",
    ReviewAction.RESCHEDULE: "Moved to a new time",
    ReviewAction.CANCEL: "Cancelled the visit",
}

REFUSALS = {
    ResultCode.SLOT_FULL: "That time was just taken. The visit was not changed. Choose another.",
    ResultCode.INVALID_SLOT: "Choose a new time first.",
    ResultCode.NO_PLACE: "This visit has no booked time to keep. Move it to a new time instead.",
    ResultCode.VISIT_CANCELLED: "The visit is already cancelled, so it cannot be kept or moved.",
    ResultCode.ALREADY_RESOLVED: "Someone already resolved this case in another way.",
    ResultCode.NOT_FOUND: "The case is no longer there. The demo data may have been reset.",
}


def render() -> None:
    system = shared.start_page(
        "Cases for a person",
        "Urgent cases are first. Nobody has looked at a case until it is assigned.",
    )
    cases = handoffs.list_handoffs()
    waiting_to_sync = sum(1 for case in cases if case["sync_pending"])
    if waiting_to_sync:
        _offer_sync(waiting_to_sync, system.mongo.ok)

    chosen = st.segmented_control(
        "Show",
        list(VIEWS),
        default="Open",
        required=True,
        key="status-filter",
        format_func=lambda name: f"{name} {_count(cases, name)}",
    )
    shown = [case for case in cases if case["status"] in VIEWS[chosen or "Open"]]
    if not shown:
        c.empty_state(
            "No cases here",
            "A call appears here when the agents cannot finish it safely on their own."
            if not cases
            else "Choose another status to see the other cases.",
        )
        return

    free = scheduling.free_slots(system.service_date) if system.service_date else []
    for case in shown:
        _case(case, [slot.value for slot in free])


def _count(cases: list[dict[str, Any]], view: str) -> int:
    return sum(1 for case in cases if case["status"] in VIEWS[view])


def _offer_sync(count: int, mongo_ok: bool) -> None:
    title = "1 case has" if count == 1 else f"{count} cases have"
    c.banner(
        "warning",
        f"{title} not reached MongoDB yet",
        "Nothing is lost: PostgreSQL has a copy, and it will be sent again.",
    )
    if mongo_ok and st.button("Send now", key="sync-now"):
        status.sync_documents()
        st.rerun()


def _case(case: dict[str, Any], free: list[str]) -> None:
    call_id = case["call_id"]
    box = c.handoff_card(
        {
            **case,
            "appliance": shared.plain(case.get("appliance")),
            "problem": shared.plain(case.get("problem")) or "Problem not given",
            "recommended_action": case.get("next_action"),
            "transcript": shared.turns(case.get("transcript")),
            "created_at": shared.show_moment(case["created_at"]),
        },
        key=call_id,
    )
    with box:
        if case["status"] == HandoffStatus.RESOLVED:
            _resolution(case)
            return
        assigned = case["status"] == HandoffStatus.ASSIGNED
        with st.container(horizontal=True):
            with st.popover(
                "Give to someone else" if assigned else "Assign",
                type="secondary" if assigned else "primary",
                key=f"assign-{call_id}",
            ):
                _assign_form(call_id)
            with st.popover(
                "Resolve", type="primary" if assigned else "secondary", key=f"resolve-{call_id}"
            ):
                _resolve_form(case, free)


def _resolution(case: dict[str, Any]) -> None:
    action = case.get("resolution")
    done = RESOLVED[ReviewAction(action)] if action and case.get("visit_id") else "Closed"
    slot = theme.slot_label(case.get("resolution_slot"))
    c.info_panel(
        "How it was resolved",
        body=f"{done}: {slot}" if slot else done,
        facts=[
            ("By", case.get("resolved_by")),
            ("When", shared.show_moment(case.get("resolved_at"))),
        ],
    )


def _assign_form(call_id: str) -> None:
    with st.form(f"assign-form-{call_id}", border=False):
        name = st.text_input(
            "Who will handle this case?",
            value=st.session_state.get("person", ""),
            max_chars=60,
            key=f"assign-name-{call_id}",
        )
        sent = st.form_submit_button("Assign", type="primary", key=f"assign-send-{call_id}")
    if not sent:
        return
    name = (name or "").strip()
    if not name:
        c.banner("info", "Enter a name first")
        return
    st.session_state["person"] = name
    _finish(handoffs.assign_handoff(call_id, name), "Case assigned")


def _resolve_form(case: dict[str, Any], free: list[str]) -> None:
    call_id = case["call_id"]
    has_visit = case.get("visit_id") is not None
    if has_visit:
        action = st.radio(
            "After talking to the customer",
            list(ACTIONS),
            format_func=ACTIONS.__getitem__,
            key=f"action-{call_id}",
        )
    else:
        action = ReviewAction.CONFIRM
        st.write("This case has no visit, so it will only be closed.")
    slot = None
    if action == ReviewAction.RESCHEDULE:
        if free:
            slot = st.selectbox(
                "New time", free, format_func=theme.slot_label, key=f"slot-{call_id}"
            )
        else:
            c.banner("info", "No time is free", "Keep the booked time, or cancel the visit.")
    name = st.text_input(
        "Your name",
        value=case.get("assigned_to") or st.session_state.get("person", ""),
        max_chars=60,
        key=f"resolve-name-{call_id}",
    )
    blocked = action == ReviewAction.RESCHEDULE and not free
    if not st.button("Save", type="primary", key=f"resolve-send-{call_id}", disabled=blocked):
        return
    name = (name or "").strip()
    if not name:
        c.banner("info", "Enter your name first")
        return
    st.session_state["person"] = name
    _finish(handoffs.resolve_handoff(call_id, action, slot, resolved_by=name), "Case resolved")


def _finish(result: HandoffResult, title: str) -> None:
    """Show a refusal here, or save the change to MongoDB and redraw the list."""
    if not result.ok:
        c.banner("warning", "Nothing was changed", REFUSALS.get(result.code, result.message))
        return
    message = theme.slot_label(result.message)
    if result.schedule and result.schedule.filled:
        filled = result.schedule.filled[0]
        message += (
            f" {filled.customer_name} from the waiting list got the free place at "
            f"{theme.slot_label(filled.slot)}."
        )
    status.sync_documents()
    shared.say("success", title, message)
    st.rerun()
