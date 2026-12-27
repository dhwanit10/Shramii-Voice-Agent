"""Run the 8 assignment cases with the real Gemini API and the shramii_test databases.

python -m scripts.run_test_cases            run all cases and write outputs/test_report.md
python -m scripts.run_test_cases --case 5   run one case and only print it

Before each case the test data is reset. After each call, the results are read back from
PostgreSQL and MongoDB and compared with the expected values. The exit code is 0 only if every
chosen case passed.
"""

import argparse
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

# Set before the app is imported, so this script can never open the main databases.
os.environ["APP_ENV"] = "test"

from sqlalchemy import text

from app.config import PROJECT_ROOT, TIMEZONE, ConfigError, Settings, get_settings
from app.db import mongo, postgres, seed
from app.db.mongo import MongoCollection
from app.graph.node_log import safe_message
from app.rag.answer import NOT_WORKING, NOT_WORKING_HINDI
from app.schemas import CustomerInput, InputType
from app.services import queries
from app.services.safety import SAFETY_MESSAGE
from app.simulation import runner
from scripts.init_db import initialise

REPORT = PROJECT_ROOT / "outputs" / "test_report.md"

PASS, FAIL, NOT_RUN = "pass", "FAIL", "not run"
SLOT_09, SLOT_11, SLOT_14, SLOT_16 = "09:00-11:00", "11:00-13:00", "14:00-16:00", "16:00-18:00"
PRICE = re.compile(r"₹|\brs\b|rupee|\d{3,}", re.IGNORECASE)

NOT_AT_HOME = "Actually, I will not be home."
AFTER_LUNCH = "Come sometime after lunch, maybe."
WANTS_FULL_SLOT = (
    "Water is leaking from my RO purifier. I live near the Bopal lake. "
    "Please come between 9 and 11 in the morning."
)
SECOND_ONE = "The second one is fine."
BURNING = "A burning smell is coming from my appliance."
REPAIR_COST = "How much will the repair cost?"
DO_NOT_CALL = "Do not call me again."


@dataclass(frozen=True)
class SavedCall:
    """What PostgreSQL and MongoDB contain after a call."""

    call_id: str
    # From PostgreSQL
    visit: dict[str, Any]
    responses: list[str]
    places: dict[str, str]  # Customer ID and booked place, for the whole schedule
    moved: dict[str, str]  # Only the places that this case changed
    double_booked: list[str]
    # From MongoDB. A document that was not saved is None.
    transcript: list[dict[str, Any]] | None
    details: dict[str, Any] | None
    log: dict[str, Any] | None
    handoff: dict[str, Any] | None

    @property
    def steps(self) -> list[dict[str, Any]]:
        """The log entries of the graph nodes, in order."""
        return self.log["execution_logs"] if self.log else []

    @property
    def nodes(self) -> list[str]:
        return [step["node"] for step in self.steps]

    def outputs(self, node: str, name: str) -> list[Any]:
        """Every value that a node wrote to one state field during the call."""
        return [
            step["output"][name]
            for step in self.steps
            if step["node"] == node and step["output"].get(name)
        ]

    def reply_to(self, customer_text: str) -> str:
        """What the agent said directly after this customer line."""
        reply: list[str] = []
        found = False
        for line in self.transcript or []:
            if line["speaker"] == "customer":
                if found:
                    break
                found = line["text"] == customer_text
            elif found:
                reply.append(line["text"])
        return " ".join(reply)


@dataclass(frozen=True)
class Check:
    name: str
    expected: str
    actual: str
    passed: bool


@dataclass(frozen=True)
class Case:
    number: int
    title: str
    customer_id: str
    calls: list[list[CustomerInput]]  # One script per call. Only case 8 has two calls.
    uses_gemini: bool
    expected: str
    checks: Callable[[list[SavedCall]], list[Check]]


@dataclass
class CaseResult:
    case: Case
    status: str
    calls: list[SavedCall] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    problem: str | None = None  # Why the case did not run or could not finish


# --- Building checks -------------------------------------------------------------------------


def equal(name: str, expected: Any, actual: Any) -> Check:
    return Check(name, show(expected), show(actual), expected == actual)


def contains(name: str, expected: str, actual: str) -> Check:
    return Check(name, f'contains "{expected}"', show(actual), expected in actual)


def outcome(
    call: SavedCall,
    *,
    status: str,
    decision: str,
    slot: str,
    responses: list[str],
    needs_human: bool = False,
    do_not_call: bool = False,
    handoff: str | None = None,
) -> list[Check]:
    """The checks that every case needs. `handoff` is the expected case, such as "urgent"."""
    log = call.log or {}
    errors = [f"{step['node']}: {step['error']}" for step in call.steps if step["error"]]
    case = call.handoff
    return [
        # A technical error also ends in a handoff, so without this check it could look correct.
        Check(
            "No step had a technical error",
            "none",
            show(errors) if call.log else "no decision log in MongoDB",
            call.log is not None and not errors,
        ),
        equal("Replies saved in PostgreSQL", responses, call.responses),
        equal("Visit status", status, call.visit["status"]),
        equal("Decision in MongoDB", decision, log.get("decision")),
        equal("Decision on the visit in PostgreSQL", decision, call.visit["last_call_outcome"]),
        Check("A reason is saved", "one line", show(log.get("reason")), bool(log.get("reason"))),
        equal("Place held", slot, call.visit["slot"]),
        equal("needs_human", needs_human, call.visit["needs_human"]),
        equal("do_not_call", do_not_call, call.visit["do_not_call"]),
        equal(
            "Handoff case in MongoDB",
            f"{handoff}, pending" if handoff else None,
            f"{case['priority']}, {case['status']}" if case else None,
        ),
        equal("Double bookings", [], call.double_booked),
    ]


# --- The checks of each case -----------------------------------------------------------------


def check_wrong_key(calls: list[SavedCall]) -> list[Check]:
    call = calls[0]
    return [
        *outcome(
            call,
            status="pending_confirmation",
            decision="invalid_input",
            slot=SLOT_09,
            responses=["dtmf: 7 (not valid)", "hangup"],
        ),
        contains(
            "Reply to key 7", "not a valid option. Please press 1, 2, or 3", call.reply_to("7")
        ),
        equal("Places changed", {}, call.moved),
    ]


def check_no_answer(calls: list[SavedCall]) -> list[Check]:
    call = calls[0]
    return [
        *outcome(
            call,
            status="pending_confirmation",
            decision="no_answer",
            slot=SLOT_11,
            responses=["no_answer"],
        ),
        equal("call_status in MongoDB", "no_answer", (call.log or {}).get("call_status")),
        equal("Places changed", {}, call.moved),
    ]


def check_not_at_home(calls: list[SavedCall]) -> list[Check]:
    call = calls[0]
    history = [
        step["state_change"]["visit_status"]["to"]
        for step in call.steps
        if "visit_status" in step["state_change"]
    ]
    return [
        *outcome(
            call,
            status="under_review",
            decision="human_handoff",
            slot=SLOT_09,
            responses=["dtmf: 1", f"speech: {NOT_AT_HOME}", "hangup"],
            needs_human=True,
            handoff="normal",
        ),
        contains("Clarifying question", "cancel it or move it", call.reply_to(NOT_AT_HOME)),
        equal(
            "Visit status during the call",
            ["pending_confirmation", "confirmed", "pending_confirmation", "under_review"],
            history,
        ),
        equal("Places changed", {}, call.moved),
    ]


def check_unclear_time(calls: list[SavedCall]) -> list[Check]:
    call = calls[0]
    details = call.details or {}
    understood = call.outputs("detail_agent", "extracted_information")
    ambiguous = understood[-1]["slot_is_ambiguous"] if understood else None
    return [
        *outcome(
            call,
            status="under_review",
            decision="human_handoff",
            slot=SLOT_16,
            responses=[f"speech: {AFTER_LUNCH}"],
            needs_human=True,
            handoff="normal",
        ),
        equal("Time marked as ambiguous", True, ambiguous),
        equal("Extracted preferred_slot", "after_lunch", details.get("preferred_slot")),
        equal("Extracted is_clear", False, details.get("is_clear")),
        equal("Places changed", {}, call.moved),
    ]


def check_full_slot(calls: list[SavedCall]) -> list[Check]:
    call = calls[0]
    refusals = [result["code"] for result in call.outputs("scheduling_tool", "tool_result")]
    offers = call.outputs("decision_agent", "offered_slots")
    in_full_slot = [customer for customer, place in call.places.items() if SLOT_09 in place]
    return [
        *outcome(
            call,
            status="rescheduled",
            decision="scheduled",
            slot=SLOT_16,
            responses=["dtmf: 3", f"speech: {WANTS_FULL_SLOT}", f"speech: {SECOND_ONE}"],
        ),
        equal("Refusal of 09:00-11:00", ["slot_full"], refusals),
        equal("Free times offered", [[SLOT_14, SLOT_16]], offers),
        contains(
            "Explanation to the customer",
            "no free place in 9 to 11 AM",
            call.reply_to(WANTS_FULL_SLOT),
        ),
        equal("Customers in 09:00-11:00", ["C101", "C102", "C103"], sorted(in_full_slot)),
        equal(
            "Places changed (C112 was waiting for the freed place)",
            {
                "C107": f"{SLOT_11} (T3) to {SLOT_16} (T3)",
                "C112": f"none to {SLOT_11} (T3)",
            },
            call.moved,
        ),
    ]


def check_burning_smell(calls: list[SavedCall]) -> list[Check]:
    call = calls[0]
    return [
        *outcome(
            call,
            status="under_review",
            decision="human_handoff",
            slot=SLOT_11,
            responses=[f"speech: {BURNING}"],
            needs_human=True,
            handoff="urgent",
        ),
        equal("Priority of the decision", "urgent", (call.log or {}).get("priority")),
        equal("Extracted is_urgent", True, (call.details or {}).get("is_urgent")),
        contains("Safety message", SAFETY_MESSAGE, call.reply_to(BURNING)),
        equal("Scheduling tool used", False, "scheduling_tool" in call.nodes),
        equal("Places changed", {}, call.moved),
    ]


def check_unknown_price(calls: list[SavedCall]) -> list[Check]:
    call = calls[0]
    answers = call.outputs("rag_tool", "rag_answer")
    answer = answers[-1] if answers else {}
    said = " ".join(line["text"] for line in call.transcript or [] if line["speaker"] == "agent")
    reply = call.reply_to(REPAIR_COST)
    failed = NOT_WORKING in reply or NOT_WORKING_HINDI in reply
    return [
        *outcome(
            call,
            status="confirmed",
            decision="human_handoff",
            slot=SLOT_14,
            responses=["dtmf: 1", f"speech: {REPAIR_COST}"],
            needs_human=True,
            handoff="normal",
        ),
        Check(
            "Knowledge base was searched",
            "at least 1 source found",
            f"{len(answer.get('sources', []))} sources found",
            bool(answer.get("sources")),
        ),
        equal("Question answered", False, answer.get("answered")),
        # If Gemini fails, the call also goes to a person. That would not prove this case.
        Check("RAG worked", "no technical failure", show(reply), bool(reply) and not failed),
        equal("Prices said by the agent", [], PRICE.findall(said) if said else None),
        equal("Places changed", {}, call.moved),
    ]


def check_do_not_call(calls: list[SavedCall]) -> list[Check]:
    first, second = calls
    said = [line["text"] for line in first.transcript or [] if line["speaker"] == "customer"]
    log = second.log or {}
    return [
        *outcome(
            first,
            status="pending_confirmation",
            decision="opted_out",
            slot=SLOT_16,
            responses=[f"speech: {DO_NOT_CALL}"],
            do_not_call=True,
        ),
        equal("Transcript in MongoDB", [DO_NOT_CALL], said),
        equal("Places changed", {}, first.moved),
        equal("Second call: call_status", "not_called", log.get("call_status")),
        equal("Second call: decision", "opted_out", log.get("decision")),
        equal("Second call: lines spoken", 0, len(second.transcript or [])),
        equal("Second call: replies saved", [], second.responses),
        equal("Second call: do_not_call", True, second.visit["do_not_call"]),
    ]


# --- The 8 cases -----------------------------------------------------------------------------


def key(value: str) -> CustomerInput:
    return CustomerInput(type=InputType.DTMF, value=value)


def speech(value: str) -> CustomerInput:
    return CustomerInput(type=InputType.SPEECH, value=value)


# Cases 6 and 8 are recognised by keyword rules, so they work without Gemini.
CASES = [
    Case(
        1,
        "Wrong key",
        "C101",
        [[key("7")]],
        False,
        "The wrong key is saved, the menu is repeated and the booking does not change.",
        check_wrong_key,
    ),
    Case(
        2,
        "No answer",
        "C106",
        [[CustomerInput(type=InputType.NO_ANSWER)]],
        False,
        "call_status is no_answer, the event is saved and the visit stays pending.",
        check_no_answer,
    ),
    Case(
        3,
        "Not at home after confirming",
        "C101",
        [[key("1"), speech(NOT_AT_HOME)]],
        True,
        "The confirmation is withdrawn and the agent asks whether to cancel or move the visit. "
        "The customer hangs up without choosing, so a person takes over.",
        check_not_at_home,
    ),
    Case(
        4,
        "Unclear time",
        "C109",
        [[speech(AFTER_LUNCH)]],
        True,
        "The time is marked as ambiguous, a person takes over and no new place is assigned.",
        check_unclear_time,
    ),
    Case(
        5,
        "Full slot",
        "C107",
        [[key("3"), speech(WANTS_FULL_SLOT), speech(SECOND_ONE)]],
        True,
        "The full slot is refused with an explanation, free times are offered and nobody is "
        "double booked.",
        check_full_slot,
    ),
    Case(
        6,
        "Burning smell",
        "C104",
        [[speech(BURNING)]],
        False,
        "Safety message, urgent handoff to a person and no routine scheduling.",
        check_burning_smell,
    ),
    Case(
        7,
        "Unknown repair cost",
        "C108",
        [[key("1"), speech(REPAIR_COST)]],
        True,
        "The knowledge base is searched, no price is invented and a person takes over.",
        check_unknown_price,
    ),
    Case(
        8,
        "Do not call again",
        "C110",
        [[speech(DO_NOT_CALL)], []],
        False,
        "The do-not-call flag and the transcript are saved, and a second call is blocked.",
        check_do_not_call,
    ),
]


# --- Running a case --------------------------------------------------------------------------


def require_test_databases(settings: Settings) -> None:
    """Stop unless both database names end in _test, because the data is deleted and re-added."""
    for name in (settings.postgres_database, settings.mongo_database):
        if not name.endswith("_test"):
            raise ConfigError("This script only runs on databases whose names end in _test.")
    settings.check_database_names()


def run_case(case: Case) -> CaseResult:
    """Reset the data, run the calls and check what was saved. An error means the case failed."""
    result = CaseResult(case, FAIL)
    try:
        seed.reset_demo_data()
        before = booked_places(queries.schedule_rows())
        for number, script in enumerate(case.calls, start=1):
            name = f"Test case {case.number}: {case.title} (call {number})"
            view = runner.run_scripted_call(case.customer_id, script, trace_name=name)
            result.calls.append(read_saved_call(view.call_id, case.customer_id, before))
        result.checks = case.checks(result.calls)
    except Exception as error:
        result.problem = safe_message(error)
        return result
    if result.checks and all(check.passed for check in result.checks):
        result.status = PASS
    return result


def run_cases(cases: list[Case], settings: Settings) -> list[CaseResult]:
    results: list[CaseResult] = []
    for case in cases:
        if case.uses_gemini and not settings.google_configured:
            result = CaseResult(case, NOT_RUN, problem="GOOGLE_API_KEY is not set.")
        else:
            result = run_case(case)
        results.append(result)
        print(f"Case {case.number} ({case.title}): {result.status}")
        # The same pause as in the batch, for keys with a low limit per minute.
        if case.uses_gemini and result.status != NOT_RUN and case is not cases[-1]:
            time.sleep(settings.batch_pause_seconds)
    return results


def read_saved_call(call_id: str, customer_id: str, before: dict[str, str]) -> SavedCall:
    """Read the results of a call from both databases."""
    visit = queries.get_customer_visit(customer_id)
    if visit is None:
        raise LookupError("The customer was not found.")
    with postgres.transaction() as db:
        rows = db.execute(
            text("""
                SELECT input_type, input_value, is_valid FROM call_responses
                WHERE call_id = :call_id ORDER BY turn
            """),
            {"call_id": call_id},
        ).all()
    responses = [
        row.input_type
        + (f": {row.input_value}" if row.input_value else "")
        + ("" if row.is_valid else " (not valid)")
        for row in rows
    ]
    schedule = queries.schedule_rows()
    places = booked_places(schedule)
    transcript = mongo.get_document(MongoCollection.CALL_TRANSCRIPTS, call_id)
    details = mongo.get_document(MongoCollection.EXTRACTED_DETAILS, call_id)
    return SavedCall(
        call_id=call_id,
        visit=visit,
        responses=responses,
        places=places,
        moved={
            customer: f"{before.get(customer, 'none')} to {places.get(customer, 'none')}"
            for customer in sorted(before.keys() | places.keys())
            if before.get(customer) != places.get(customer)
        },
        double_booked=find_double_bookings(schedule),
        transcript=transcript["transcript"] if transcript else None,
        details=details["extracted_details"] if details else None,
        log=mongo.get_document(MongoCollection.AGENT_DECISION_LOGS, call_id),
        handoff=mongo.get_document(MongoCollection.HUMAN_HANDOFF_CASES, call_id),
    )


def booked_places(schedule: list[dict[str, Any]]) -> dict[str, str]:
    return {row["customer_id"]: f"{row['slot']} ({row['technician_id']})" for row in schedule}


def find_double_bookings(schedule: list[dict[str, Any]]) -> list[str]:
    """Return technicians with two visits at once and customers with two places."""
    technicians = Counter(f"{row['technician_id']} at {row['slot']}" for row in schedule)
    customers = Counter(row["customer_id"] for row in schedule)
    return [name for name, total in [*technicians.items(), *customers.items()] if total > 1]


# --- The report ------------------------------------------------------------------------------


def show(value: Any) -> str:
    """Write a value in plain words."""
    if value is None:
        return "none"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, dict):
        return "; ".join(f"{name}: {show(item)}" for name, item in value.items()) or "none"
    if isinstance(value, list):
        return ", ".join(show(item) for item in value) or "none"
    return str(value)


def cell(value: str) -> str:
    """Keep a value inside its table cell."""
    return " ".join(value.split()).replace("|", "\\|")


def table_row(*values: str) -> str:
    return "| " + " | ".join(cell(value) for value in values) + " |"


def input_text(case: Case) -> str:
    """The customer's actions, such as: key 1, then "Actually, I will not be home."."""
    names = {InputType.NO_ANSWER: "no answer", InputType.HANGUP: "hang-up"}
    calls = []
    for script in case.calls:
        actions = [
            f"key {item.value}"
            if item.type is InputType.DTMF
            else names.get(item.type) or f'"{item.value}"'
            for item in script
        ]
        calls.append(", then ".join(actions) or "a second call is started")
    return f"{case.customer_id}: " + "; ".join(calls)


def actual_text(result: CaseResult) -> str:
    """One line with what the databases contain after the last call."""
    parts = [result.problem] if result.problem else []
    if result.calls:
        call = result.calls[-1]
        log = call.log or {}
        case = f"{call.handoff['priority']} handoff case" if call.handoff else "no handoff case"
        parts.append(
            f"Visit {call.visit['status']}, decision {show(log.get('decision'))}, "
            f"place {show(call.visit['slot'])}, {case}, "
            f"do_not_call {show(call.visit['do_not_call'])}. {log.get('reason') or ''}"
        )
    failed = [check.name for check in result.checks if not check.passed]
    if failed:
        parts.append(f"Failed checks: {', '.join(failed)}.")
    return " ".join(parts) or "Nothing was saved."


def build_report(results: list[CaseResult], settings: Settings) -> str:
    totals = Counter(result.status for result in results)
    lines = [
        "# Test report: the 8 assignment cases",
        "",
        "Written by `python -m scripts.run_test_cases` from a real run. The actual results were "
        "read from PostgreSQL and MongoDB after each call.",
        "",
        f"- Date: {datetime.now(ZoneInfo(TIMEZONE)):%Y-%m-%d %H:%M} ({TIMEZONE})",
        f"- Models: {settings.gemini_model} and {settings.gemini_embedding_model}",
        f"- Databases: PostgreSQL `{settings.postgres_database}`, "
        f"MongoDB `{settings.mongo_database}`, reset before each case",
        f"- Result: {totals[PASS]} passed, {totals[FAIL]} failed, {totals[NOT_RUN]} not run",
        "",
        "| Case | Input | Expected | Actual | Result |",
        "|---|---|---|---|---|",
    ]
    for result in results:
        case = result.case
        title = f"{case.number}. {case.title}"
        lines.append(
            table_row(title, input_text(case), case.expected, actual_text(result), result.status)
        )
    for result in results:
        lines += ["", *case_section(result)]
    return "\n".join(lines) + "\n"


def case_section(result: CaseResult) -> list[str]:
    case = result.case
    lines = [f"## Case {case.number}: {case.title} ({result.status})"]
    if result.problem:
        lines += ["", f"Problem: {result.problem}"]
    for number, call in enumerate(result.calls, start=1):
        lines += ["", f"### Conversation of call {number}", ""]
        lines += [
            f"- **{line['speaker'].capitalize()}:** {cell(line['text'])}"
            for line in call.transcript or []
        ] or ["No conversation was saved."]
        lines += [
            "",
            f"- Extracted details: {show(call.details)}",
            f"- Reason: {show((call.log or {}).get('reason'))}",
            f"- Steps: {show(call.nodes)}",
        ]
    if result.checks:
        lines += ["", "| Check | Expected | Actual | Result |", "|---|---|---|---|"]
        lines += [
            table_row(
                check.name, check.expected, check.actual, PASS if check.passed else f"**{FAIL}**"
            )
            for check in result.checks
        ]
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the 8 assignment cases.")
    parser.add_argument(
        "--case", type=int, choices=[case.number for case in CASES], help="run only this case"
    )
    chosen = parser.parse_args().case
    # Windows terminals often use an old encoding that cannot print every character.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        settings = get_settings()
        require_test_databases(settings)
        initialise("test")
    except Exception as error:
        print(f"Stopped before the first case: {safe_message(error)}", file=sys.stderr)
        return 1

    cases = [case for case in CASES if chosen in (None, case.number)]
    results = run_cases(cases, settings)
    report = build_report(results, settings)
    if chosen is None:
        REPORT.parent.mkdir(exist_ok=True)
        REPORT.write_text(report, encoding="utf-8")
        print(f"Report: {REPORT}")
    else:
        # One case must not replace the report of all 8.
        print(f"\n{report}\n{REPORT.name} was not changed.")
    return 0 if all(result.status == PASS for result in results) else 1


if __name__ == "__main__":
    sys.exit(main())
