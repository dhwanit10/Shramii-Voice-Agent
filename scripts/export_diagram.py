"""Write docs/flow_diagram.md from the real call graph. It needs no database and no API key.

python -m scripts.export_diagram
"""

import re
import sys

from app.config import PROJECT_ROOT
from app.graph import rules
from app.graph.build import NODES, mermaid_text
from app.graph.routing import (
    CALLING_AGENT,
    DECISION_AGENT,
    DETAIL_AGENT,
    HUMAN_HANDOFF,
    PERSISTENCE,
    RAG_TOOL,
    SCHEDULING_TOOL,
    WAIT_FOR_CUSTOMER,
)

DIAGRAM_FILE = PROJECT_ROOT / "docs" / "flow_diagram.md"

DESCRIPTIONS = {
    CALLING_AGENT: "Checks do-not-call, greets the customer, reads the menu and handles keys 1, 2 "
    "and 3. Repeats the menu after a wrong key. Uses no AI.",
    WAIT_FOR_CUSTOMER: "Pauses the call until the customer presses a key, speaks or hangs up. "
    "The paused call is saved in PostgreSQL.",
    DETAIL_AGENT: "Checks each reply for danger and do-not-call with keyword rules, then uses "
    "Gemini to understand it. Collects the problem, a landmark and a time, and asks for what is "
    "missing.",
    DECISION_AGENT: "Decides with fixed Python rules whether to confirm, cancel, move or hand "
    "over the visit. Offers other times if a slot is full. Uses no AI.",
    RAG_TOOL: "Answers a question from the FAQ, price list and policies. If they have no "
    "confirmed answer, it does not guess and asks for a person.",
    SCHEDULING_TOOL: "Changes the booking in PostgreSQL, which prevents double booking. If the "
    "slot is full, it goes back to the Decision Agent.",
    HUMAN_HANDOFF: "Creates a case for a person with the priority, transcript and next action. "
    "The booked place is kept.",
    PERSISTENCE: "Saves the result in PostgreSQL and sends the documents to MongoDB. Every call "
    "ends here.",
}

HANDOFF_REASONS = [
    "The customer reports danger, such as a burning smell, smoke, sparks or a shock. This case "
    "is urgent.",
    'The time or the reply is unclear, such as "after lunch, maybe".',
    f"Gemini's confidence in its reading is below {rules.MIN_CONFIDENCE}, or the customer wants "
    "something the agent cannot do.",
    "The knowledge base has no confirmed answer, such as an unknown repair price.",
    f"Details are still missing after the agent has asked {rules.MAX_DETAIL_QUESTIONS} times.",
    "The customer will not be home and does not choose between cancelling and moving the visit.",
    "The customer hangs up after making a choice but before the call is complete.",
    f"The call has no result after {rules.MAX_TURNS} replies.",
    "The customer has no visit, or the booking cannot be changed.",
    "A technical error stops a step, for example when Gemini is not available.",
]

# Dark text on light boxes, so the diagram is readable in GitHub's light and dark themes.
STYLES = """\
\tclassDef default fill:#E2EFF9,stroke:#0B5C98,color:#12232F
\tclassDef first fill:#E6ECF1,stroke:#445865,color:#12232F
\tclassDef last fill:#E6ECF1,stroke:#445865,color:#12232F"""


def github_mermaid(diagram: str) -> str:
    """Replace the HTML labels and the colours. The nodes and arrows stay exactly the same."""
    for name, label in (("__start__", "Call starts"), ("__end__", "Call ends")):
        html_label = f"([<p>{name}</p>])"
        if html_label not in diagram:
            raise RuntimeError(f"LangGraph now writes {name} differently. Update this script.")
        diagram = diagram.replace(html_label, f'(["{label}"])')
    diagram = re.sub(r"^\s*classDef .*\n?", "", diagram, flags=re.MULTILINE)
    return f"{diagram.strip()}\n{STYLES}"


def build_page() -> str:
    nodes = {*NODES, WAIT_FOR_CUSTOMER}
    if nodes != set(DESCRIPTIONS):
        different = ", ".join(sorted(nodes ^ set(DESCRIPTIONS)))
        raise RuntimeError(f"Update DESCRIPTIONS in this script. Different nodes: {different}")
    lines = [
        "# Call flow",
        "",
        "This diagram is made from the real LangGraph graph. To update it, run "
        "`python -m scripts.export_diagram`.",
        "",
        "```mermaid",
        github_mermaid(mermaid_text()),
        "```",
        "",
        # Line styles are not explained, because some Mermaid versions draw dotted lines as solid.
        "If a step has several arrows, it follows one of them each time it runs.",
        "",
        "## What each step does",
        "",
        "| Step | What it does |",
        "|---|---|",
        *(f"| `{name}` | {description} |" for name, description in DESCRIPTIONS.items()),
        "",
        "## When a call goes to a person",
        "",
        *(f"- {reason}" for reason in HANDOFF_REASONS),
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    DIAGRAM_FILE.parent.mkdir(exist_ok=True)
    DIAGRAM_FILE.write_text(build_page(), encoding="utf-8")
    print(f"Diagram: {DIAGRAM_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
