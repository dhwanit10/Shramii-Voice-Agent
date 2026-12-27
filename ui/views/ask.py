"""Ask a question: see what the knowledge search finds and answers."""

from __future__ import annotations

import streamlit as st

from app import rag
from app.rag.answer import MAX_DISTANCE
from app.schemas import RagResult
from ui import components as c
from ui import shared

EXAMPLES = [
    "What are your working hours?",
    "फ्रिज की मरम्मत का खर्च कितना है?",
    "Do you repair laptops?",
]


def render() -> None:
    system = shared.start_page(
        "Ask a question",
        "Try the search that answers customers from the FAQ, price list and service policies.",
        needs_database=False,
        uses_ai=True,
    )
    c.banner(
        "info",
        "This page is not part of a customer's call",
        "It only shows whether a call would be handed to a person. It does not create a case.",
    )
    with st.form("ask-form", border=False):
        question = st.text_input(
            "Question",
            key="question",
            placeholder="Hindi or English, then Enter",
            max_chars=300,
            disabled=not system.google_ready,
        )
        asked = st.form_submit_button("Ask", type="primary", disabled=not system.google_ready)
    with st.container(horizontal=True):
        for index, text in enumerate(EXAMPLES):
            st.button(text, key=f"question-{index}", on_click=_fill, args=(text,))

    if asked and not (question or "").strip():
        c.banner("info", "Type a question first")
    elif asked:
        with st.spinner("Searching the documents"):
            answer = rag.answer_question(question.strip())
        st.session_state["answer"] = (question.strip(), answer)

    saved = st.session_state.get("answer")
    if saved:
        _show(*saved)
    else:
        c.empty_state("No question yet", "The answer and the documents behind it appear here.")
    _index()


def _fill(text: str) -> None:
    st.session_state["question"] = text


def _show(question: str, result: RagResult) -> None:
    left, right = st.columns([1, 1.4], gap="large")
    with left:
        c.section("Answer")
        facts: list[tuple[str, object]] = [("Asked", question)]
        if result.matched_price_item_id:
            facts.append(("Price item", result.matched_price_item_id))
        c.info_panel(
            "What the customer would hear",
            [("system", "handed_over" if result.needs_human else "answered")],
            result.answer,
            facts,
        )
    with right:
        c.section(
            "Documents found",
            f"Match score from 0 to 1, where higher is closer. The limit is {_LIMIT:.2f}.",
        )
        c.source_list([_source(source.model_dump()) for source in result.sources], _LIMIT)


# The search returns a cosine distance, where lower is closer, and accepts up to MAX_DISTANCE.
# The page shows similarity instead (1 - distance), so both the scores and the limit are turned.
_LIMIT = 1 - MAX_DISTANCE


def _source(source: dict[str, object]) -> dict[str, object]:
    title, _, text = str(source["text"]).partition("\n")
    return {
        "title": title,
        "text": text,
        "source": f"{source['source']}, {source['item_id']}",
        "score": 1 - float(str(source["score"])),
    }


def _index() -> None:
    index = rag.index_status()
    c.info_panel(
        "Search index",
        [("system", "ready" if index.ready else "not_built")],
        index.message,
        [("Documents", index.documents), ("Model", index.embedding_model)],
    )
