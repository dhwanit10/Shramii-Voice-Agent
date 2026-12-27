"""Development page: every shared component with made-up data.

Run from the project root:  streamlit run ui/_gallery.py
Nothing here touches a database, and none of these people exist.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import streamlit as st  # noqa: E402

from ui import components as c  # noqa: E402
from ui import theme  # noqa: E402

HINDI = (
    "नमस्ते, मेरा फ्रिज दो दिन से ठंडा नहीं कर रहा है और नीचे से पानी भी टपक रहा है। "
    "घर रेलवे स्टेशन के पास, पुराने डाकघर वाली गली में है। "
    "कृपया दोपहर दो बजे के बाद ही तकनीशियन भेजें, सुबह घर पर कोई नहीं रहेगा।"
)
SCRIPT = "<script>alert('customer text')</script><img src=x onerror=alert(1)> <b>not bold</b>"

TECHS = ["Sample Tech Asha", "Sample Tech Bilal", "Sample Tech Chitra"]
S1, S2, S3, S4 = theme.SLOTS


def _place(
    tech: int, slot: str, cid: str, name: str, item: str, status: str, **more: object
) -> dict[str, object]:
    return {
        "technician": TECHS[tech],
        "slot": slot,
        "state": "held",
        "customer_id": cid,
        "customer_name": name,
        "appliance": item,
        "status": status,
        **more,
    }


PLACES: list[dict[str, object]] = [
    _place(0, S1, "X01", "Sample Asmita", "Refrigerator", "confirmed"),
    _place(1, S1, "X11", "Sample Kabir", "Microwave", "pending_confirmation"),
    _place(2, S1, "X13", "Sample Meher", "Washing machine", "rescheduled"),
    _place(0, S2, "X04", "Sample Devika", "Water heater", "under_review", state="under_review"),
    _place(1, S2, "X06", "Sample Farhan", "Refrigerator", "pending_confirmation"),
    _place(2, S2, "X12", "नमूना ग्राहक लक्ष्मीनारायण", "Air conditioner", "confirmed"),
    _place(0, S3, "X05", "Sample Esha", "Washing machine", "confirmed"),
    _place(
        1,
        S3,
        "X08",
        "Sample Harsh Vardhan Raghunathan",
        "Refrigerator",
        "confirmed",
        needs_human=True,
    ),
    {"technician": TECHS[2], "slot": S3, "state": "free"},
    _place(0, S4, "X09", "Sample Ila", "Microwave", "under_review", state="under_review"),
    _place(1, S4, "X10", "Sample Jai", "Dishwasher", "reschedule_requested"),
    {"technician": TECHS[2], "slot": S4, "state": "free"},
]

TURNS: list[dict[str, object]] = [
    {"role": "system", "text": "Call started", "time": "10:02"},
    {
        "role": "agent",
        "time": "10:02",
        "text": (
            "Hello, this is the home appliance repair service. Your repair visit is scheduled for "
            "tomorrow. Press 1 to confirm tomorrow's visit, 2 to cancel, or 3 to reschedule."
        ),
    },
    {"role": "customer", "type": "dtmf", "value": "7", "time": "10:02"},
    {
        "role": "agent",
        "text": "Sorry, that is not a valid option. Please press 1, 2, or 3.",
        "time": "10:03",
    },
    {"role": "customer", "type": "dtmf", "value": "1", "time": "10:03"},
    {"role": "agent", "text": "Thank you. What is wrong with the appliance?", "time": "10:03"},
    {"role": "customer", "type": "speech", "text": HINDI, "time": "10:04"},
    {"role": "customer", "type": "speech", "text": SCRIPT, "time": "10:04"},
    {"role": "system", "type": "hangup", "time": "10:05"},
]

DETAILS: dict[str, object] = {
    "appliance": "refrigerator",
    "problem": "cooling_issue",
    "landmark": "रेलवे स्टेशन",
    "preferred_slot": "afternoon",
    "language": "Hindi",
    "is_clear": True,
    "is_urgent": False,
    "needs_human": False,
    "reason": None,
}

COUNTS = {"scheduled": 5, "cancelled": 1, "human_handoff": 3, "no_answer": 1, "opted_out": 1}


def summary_page() -> None:
    c.page_header(
        "Tomorrow's visits",
        "Who has confirmed, who still needs a call, and where there is room.",
        [("Service date", "Monday 1 January"), ("Data", "Sample only")],
    )
    c.banner(
        "warning",
        "This data is for a past date",
        "The visits were loaded for 1 January. Reset the demo data to move them to tomorrow.",
    )
    c.kpi_row(
        [
            {"label": "Total visits", "value": 10, "note": "3 technicians"},
            {"label": "Confirmed", "value": 5, "tone": "green"},
            {"label": "Rescheduled", "value": 1, "tone": "teal"},
            {"label": "Cancelled", "value": 1, "tone": "plum"},
            {"label": "No answer", "value": 1, "tone": "slate"},
            {"label": "Waiting list", "value": 4, "tone": "violet"},
            {"label": "Need a person", "value": 3, "tone": "orange", "note": "1 urgent"},
            {"label": "Technicians free", "value": 1, "note": "2 places left"},
        ]
    )
    c.section("Schedule", "The folded corner shows the visit status.")
    c.slot_board(PLACES, TECHS)
    left, right = st.columns(2, gap="large")
    with left:
        c.call_outcomes_chart(COUNTS, note="11 calls today")
    with right:
        c.technician_workload_chart(
            [
                {"technician": TECHS[0], "held": 2, "under_review": 2, "free": 0},
                {"technician": TECHS[1], "held": 4, "under_review": 0, "free": 0},
                {"technician": TECHS[2], "held": 2, "under_review": 0, "free": 2},
            ],
            note="Four places each",
        )
    c.section("Visits")
    first, second, _ = st.columns([1, 1, 2])
    first.selectbox("Technician", ["All technicians", *TECHS])
    second.multiselect("Status", [s.label for s in theme.VISIT_STATUS.values()])
    c.data_table(
        [
            {
                "slot": S1,
                "name": "Sample Asmita",
                "appliance": "Refrigerator",
                "problem": "Not cooling",
                "landmark": "Railway station",
                "status": "confirmed",
                "decision": "scheduled",
            },
            {
                "slot": S2,
                "name": "नमूना ग्राहक",
                "appliance": "Water heater",
                "problem": HINDI,
                "landmark": None,
                "status": "under_review",
                "decision": "human_handoff",
            },
            {
                "slot": S3,
                "name": SCRIPT,
                "appliance": "Microwave",
                "problem": None,
                "landmark": "City library",
                "status": "cancelled",
                "decision": "cancelled",
            },
        ],
        {
            "slot": "Time",
            "name": "Customer",
            "appliance": "Appliance",
            "problem": "Problem",
            "landmark": "Landmark",
            "status": "Status",
            "decision": "Decision",
        },
        {"status": "visit", "decision": "decision"},
    )


def call_page() -> None:
    c.page_header("Call a customer", "Play the customer's side: press a key or type what they say.")
    left, middle, right = st.columns([1.05, 1.25, 1], gap="medium")
    with left:
        c.customer_card(
            {
                "customer_id": "X01",
                "name": "Sample Asmita",
                "phone": "00000 00001",
                "language": "Hindi",
                "status": "confirmed",
                "needs_human": True,
                "slot": S1,
                "service_date": "Monday 1 January",
                "technician": TECHS[0],
                "appliance": "Refrigerator",
                "problem": HINDI,
                "address": "Flat 0, Example Residency, Test Road",
                "landmark": None,
            }
        )
        c.customer_card({"name": SCRIPT, "status": "waiting_list", "do_not_call": True})
    with middle:
        c.call_transcript(TURNS, "Sample Asmita", "On the call", live=True, height=520)
        st.text_input("What the customer says", placeholder="Type in Hindi or English")
        with st.container(horizontal=True):
            st.button("Send reply", type="primary")
            st.button("No answer")
            st.button("Hang up")
    with right:
        pressed = c.dialler("gallery")
        st.write(f"Last key: {pressed or 'none'}")
        c.json_panel(DETAILS, "Repair details")
    c.section("Before a call")
    one, two = st.columns(2, gap="medium")
    with one:
        c.call_transcript([])
    with two:
        c.dialler("off", disabled=True)


def review_page() -> None:
    c.page_header(
        "Cases for a person",
        "Urgent cases are first. Nobody has looked at a case until it is assigned.",
    )
    with (
        c.handoff_card(
            {
                "customer_id": "X04",
                "customer_name": "Sample Devika",
                "appliance": "Water heater",
                "problem": "Burning smell",
                "priority": "urgent",
                "status": "pending",
                "sync_pending": True,
                "reason": "Customer reported a burning smell from the appliance.",
                "recommended_action": "Call back now. Ask them to keep the appliance unplugged.",
                "created_at": "1 January, 10:05",
                "transcript": TURNS,
            },
            key="x04",
        ),
        st.container(horizontal=True),
    ):
        st.button("Assign to me", type="primary", key="a1")
        st.button("Resolve", key="a2")
    c.handoff_card(
        {
            "customer_id": "X09",
            "customer_name": "नमूना ग्राहक " + SCRIPT,
            "appliance": "Microwave",
            "priority": "normal",
            "status": "assigned",
            "reason": HINDI,
            "assigned_to": "Sample Person",
            "created_at": "1 January, 10:20",
            "transcript": [],
        },
        key="x09",
    )
    c.section("How one call ran")
    c.execution_timeline(
        [
            {
                "node": "calling_agent",
                "state": "done",
                "duration_ms": 42,
                "note": "Key 1, asked for details",
                "input": {"type": "dtmf", "value": "1"},
                "output": {"visit_status": "confirmed"},
            },
            {
                "node": "detail_agent",
                "state": "done",
                "duration_ms": 1840,
                "note": HINDI,
                "input": {"type": "speech", "value": HINDI + SCRIPT},
                "output": DETAILS,
            },
            {
                "node": "rag_tool",
                "state": "failed",
                "duration_ms": 20011,
                "input": {"question": "Compressor price?"},
                "error": "No answer from the language model in 20 seconds. Sent to a person.",
            },
            {"node": "wait_for_customer", "state": "waiting"},
            {"node": "scheduling_tool", "state": "running"},
            {"node": "persistence", "state": "skipped"},
        ]
    )
    c.section("Sources for an answer")
    c.source_list(
        [
            {
                "title": "Refrigerator cooling repair",
                "source": "price-list, item P02",
                "score": 0.82,
                "text": "Demo price: ₹499 onwards. The technician confirms the final price.",
            },
            {
                "title": "क्या आप फ्रिज ठीक करते हैं?",
                "source": "faq, item F01",
                "score": 0.64,
                "text": HINDI,
            },
            {"title": "Service hours", "source": "policy, item S03", "score": 0.31, "text": SCRIPT},
        ],
        threshold=0.55,
    )
    c.section("Messages")
    c.banner(
        "info", "Tracing is off", "Add LANGSMITH_API_KEY to .env to record each run in LangSmith."
    )
    c.banner("success", "All 10 calls finished")
    c.banner(
        "warning",
        "2 cases have not reached MongoDB",
        "They are safe in PostgreSQL and will be sent again.",
    )
    c.banner(
        "error",
        "PostgreSQL is not reachable",
        "Start the database, then reload this page. No visits were changed.",
    )
    c.section("Every label")
    for kind, values in theme.STYLES.items():
        with st.container(horizontal=True, gap="small"):
            for value in values:
                if kind == "priority":
                    c.priority_chip(value)
                else:
                    c.status_chip(value, kind)  # type: ignore[arg-type]
    c.status_chip("a_new_code")
    c.section("When there is nothing yet")
    c.call_outcomes_chart({}, key="none")
    c.technician_workload_chart([], key="none2")
    c.slot_board([])
    c.execution_timeline([])
    c.source_list([])
    c.data_table([], {})
    c.kpi_card("Calls left", None, "Not loaded")


st.set_page_config(page_title="Component gallery", layout="wide")
theme.load_css()
c.brand("Shramii", "Component gallery")
st.navigation(
    [
        st.Page(summary_page, title="Tomorrow's visits", url_path="summary", default=True),
        st.Page(call_page, title="Call a customer", url_path="call"),
        st.Page(review_page, title="Cases and logs", url_path="review"),
    ]
).run()
