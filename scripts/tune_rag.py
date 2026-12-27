"""Choose the distance limit for RAG and check the answers with the real Gemini API.

python -m scripts.tune_rag             measure, answer everything and write outputs/rag_tuning.md
python -m scripts.tune_rag --pause 10  wait longer between requests if the free tier refuses them

The limit is chosen from the 8 known and 8 unknown questions. The fresh questions are only used
to check it. To use a new limit, change MAX_DISTANCE in app/rag/answer.py.
"""

import argparse
import sys
import time
from dataclasses import dataclass

from app.config import PROJECT_ROOT, get_settings
from app.rag import answer
from app.schemas import RagResult, RagSource
from app.services.llm import describe_error

REPORT = PROJECT_ROOT / "outputs" / "rag_tuning.md"


@dataclass(frozen=True)
class Question:
    text: str
    expected_item: str | None = None  # None means the knowledge base cannot answer it.


# Several known questions are deliberately worded unlike the FAQ, because customers do that.
# In a first run all of them were close to the FAQ's wording. That run chose 0.25, which would have
# refused a loosely worded Hindi warranty question (0.257) that the FAQ does answer.
TUNING_QUESTIONS = [
    Question("I want a different day", "faq-reschedule"),
    Question("What time do you close?", "faq-service-hours"),
    Question("Is the inspection charge refundable?", "faq-inspection-refund"),
    Question("How much does microwave repair cost?", "price-microwave"),
    Question("My fridge is not cooling. What will you charge?", "price-refrigerator-cooling"),
    Question("क्या मैं UPI से पैसे दे सकता हूँ?", "faq-payment"),
    Question("वॉशिंग मशीन ठीक करने में कितना खर्च आएगा?", "price-washing-machine"),
    Question("Kya aap aaj hi technician bhej sakte hain?", "faq-same-day"),
    Question("How much will the repair cost?"),
    Question("How much is compressor replacement for my fridge?"),
    Question("What is the price of a new washing machine motor?"),
    Question("Do you have an office in Dubai?"),
    Question("Are you hiring technicians?"),
    Question("What will the weather be like tomorrow?"),
    Question("क्या मैं किस्तों में पैसे दे सकता हूँ?"),
    Question("टीवी की स्क्रीन बदलने का कितना लगेगा?"),
]

FRESH_QUESTIONS = [
    Question("Will I have to be there when he comes?", "faq-someone-home"),
    Question("AC ki safai ka kya charge hai?", "price-ac-cleaning"),
    Question("मुझे कैसे पता चलेगा कि आया हुआ आदमी आपकी कंपनी का है?", "faq-technician-id"),
    Question("What do you take for a washing machine that won't spin?", "price-washing-machine"),
    Question("My microwave runs but the food stays cold. Charges?", "price-microwave"),
    Question("Total kitna kharcha aayega?"),
    Question("Washing machine ka drum badalne ka kitna lagega?"),
    Question("What would a new microwave door cost me?"),
    Question("Can you also paint my kitchen?"),
    Question("एसी की गैस भरवाने का क्या रेट है?"),
]


def distance_needed(question: Question, sources: list[RagSource]) -> float | None:
    """The expected source's distance. For an unknown question, the closest source's distance."""
    if question.expected_item is None:
        return sources[0].score
    return next((s.score for s in sources if s.item_id == question.expected_item), None)


def choose_limit(known: list[float], unknown: list[float]) -> float:
    """Keep every known question, then stop as many unknown questions as possible."""
    hardest_known = max(known)
    further_away = [distance for distance in unknown if distance > hardest_known]
    # Halfway to the next unknown question leaves the same margin on both sides.
    limit = (hardest_known + min(further_away)) / 2 if further_away else hardest_known + 0.05
    return round(limit, 2)


def is_correct(question: Question, result: RagResult) -> bool:
    if question.expected_item is None:
        return not result.answered and result.needs_human and result.matched_price_item_id is None
    if question.expected_item.startswith("price-"):
        return result.answered and result.matched_price_item_id == question.expected_item
    return result.answered


def table_row(question: Question, result: RagResult, limit: float) -> str:
    needed = distance_needed(question, result.sources)
    closest = result.sources[0]
    cells = [
        question.text,
        question.expected_item or "must hand off",
        "not found" if needed is None else f"{needed:.3f}",
        f"{closest.item_id} ({closest.score:.3f})",
        "yes" if closest.score <= limit else "no",
        "answered" if result.answered else "handed off",
        result.answer.replace("|", "/"),
        "pass" if is_correct(question, result) else "**FAIL**",
    ]
    return "| " + " | ".join(cells) + " |"


def ask_all(questions: list[Question], pause: float) -> list[RagResult]:
    """Answer the questions one at a time. Stop if Gemini fails, so no result is made up."""
    results = []
    for question in questions:
        time.sleep(pause)
        result = answer.answer_question(question.text)
        if result.answer in (answer.NOT_WORKING, answer.NOT_WORKING_HINDI):
            raise RuntimeError(f"Gemini stopped answering at: {question.text}")
        results.append(result)
        print(
            "ok  " if is_correct(question, result) else "FAIL", question.text, "->", result.answer
        )
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Tune and check the RAG distance limit.")
    parser.add_argument("--pause", type=float, default=5, help="seconds between questions")
    pause = parser.parse_args().pause
    # Windows terminals often use an old encoding that cannot print Hindi.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        tuning = ask_all(TUNING_QUESTIONS, pause)
        fresh = ask_all(FRESH_QUESTIONS, pause)
    except Exception as error:
        text = str(error) if type(error) is RuntimeError else describe_error(error)
        print(f"Stopped without writing a report. {text}", file=sys.stderr)
        return 1

    known: list[float] = []
    unknown: list[float] = []
    for question, result in zip(TUNING_QUESTIONS, tuning, strict=True):
        needed = distance_needed(question, result.sources)
        if needed is None:
            print(f"The right source was not in the top {answer.TOP_K}: {question.text}")
            return 1
        (unknown if question.expected_item is None else known).append(needed)

    chosen = choose_limit(known, unknown)
    in_use = answer.MAX_DISTANCE
    stopped = sum(distance > chosen for distance in unknown)
    pairs = [*zip(TUNING_QUESTIONS, tuning, strict=True), *zip(FRESH_QUESTIONS, fresh, strict=True)]
    passed = [is_correct(question, result) for question, result in pairs]
    tuning_passed = sum(passed[: len(tuning)])
    fresh_passed = sum(passed[len(tuning) :])

    header = [
        "| Question | Expected source | Its distance | Closest source | Within limit "
        "| Outcome | Reply | Result |",
        "|---|---|---|---|---|---|---|---|",
    ]
    rows = [table_row(question, result, in_use) for question, result in pairs]
    lines = [
        "# RAG distance limit",
        "",
        f"Written by `scripts/tune_rag.py` on {time.strftime('%Y-%m-%d %H:%M')} from real "
        f"requests to {get_settings().gemini_model} and {get_settings().gemini_embedding_model}.",
        "",
        "Distances are cosine distances: lower means more related.",
        "",
        "The limit is halfway between the hardest known question and the next unknown question "
        "beyond it, so that no known question is refused. A first run used known questions "
        "worded like the FAQ and chose 0.25. That would have refused a loosely worded Hindi "
        "warranty question (0.257), so three known questions were replaced with looser ones.",
        "",
        "In a second run the fresh question about a washing machine that won't spin was wrongly "
        "handed off. The prompt now says that '<appliance> repair' covers ordinary faults.",
        "",
        f"- Known questions: {min(known):.3f} to {max(known):.3f} (distance of the right source)",
        f"- Unknown questions: {min(unknown):.3f} to {max(unknown):.3f} (distance of the closest "
        "source)",
        f"- **Chosen limit: {chosen}.** Limit used in this run: {in_use}.",
        f"- The limit alone stops {stopped} of {len(unknown)} unknown questions. The others are "
        "about repairs, so they are close to real sources. They are stopped by the LLM's "
        "`answerable` field and by the price checks in Python.",
        f"- Correct outcomes: {tuning_passed} of {len(tuning)} tuning questions and "
        f"{fresh_passed} of {len(fresh)} fresh questions.",
        "",
        "## Questions used to choose the limit",
        "",
        *header,
        *rows[: len(tuning)],
        "",
        "## Fresh questions, not used to choose the limit",
        "",
        *header,
        *rows[len(tuning) :],
        "",
    ]
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    if chosen != in_use:
        print(f"Set MAX_DISTANCE = {chosen} in app/rag/answer.py, then run this again.")
    return 0 if all(passed) else 1


if __name__ == "__main__":
    raise SystemExit(main())
