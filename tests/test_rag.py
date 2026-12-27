"""RAG without the network: fake embeddings for the index and a fake model for the answer."""

import re
from pathlib import Path

import pytest
from langchain_core.embeddings import Embeddings

from app.config import ConfigError
from app.rag import answer, index
from app.rag.answer import DraftAnswer, answer_question, check_draft, mentions_price
from app.rag.index import IndexConfig, index_status, open_index
from app.rag.knowledge import PRICE_LIST_FILE, knowledge_files, load_documents
from app.schemas import RagSource


class WordEmbeddings(Embeddings):
    """Counts a few words. Texts that share a word are close together."""

    WORDS = ("refrigerator", "washing", "microwave", "warranty", "payment", "reschedule")

    def __init__(self) -> None:
        self.document_calls = 0

    def embed_query(self, text: str) -> list[float]:
        return [0.01] + [float(text.lower().count(word)) for word in self.WORDS]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        self.document_calls += 1
        return [self.embed_query(text) for text in texts]


@pytest.fixture
def config(tmp_path: Path) -> IndexConfig:
    folder = tmp_path / "knowledge"
    folder.mkdir()
    for path in knowledge_files():
        (folder / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    return IndexConfig(knowledge_dir=folder, chroma_dir=tmp_path / "chroma", model="fake")


# --- Knowledge files -------------------------------------------------------------------------


def test_knowledge_covers_the_assignment() -> None:
    documents = {str(document.id): document for document in load_documents()}
    faqs = [d for d in documents.values() if d.metadata["source"] == "faq.md"]
    prices = [d for d in documents.values() if d.metadata["source"] == PRICE_LIST_FILE]
    assert 12 <= len(faqs) <= 15
    assert "₹199" in documents["price-basic-inspection"].page_content
    assert "₹499 onwards" in documents["price-refrigerator-cooling"].page_content
    assert "₹399 onwards" in documents["price-washing-machine"].page_content
    assert "₹299 onwards" in documents["price-microwave"].page_content
    assert all("Demo price" in d.page_content for d in prices)
    assert not any("compressor" in d.page_content.lower() for d in documents.values())
    # Amounts appear only in the price list, so no other text can suggest a price.
    assert not any("₹" in d.page_content for d in documents.values() if d not in prices)


def test_heading_without_id_is_refused(tmp_path: Path) -> None:
    (tmp_path / "bad.md").write_text("# Title\n\n## No ID here\nText", encoding="utf-8")
    with pytest.raises(ValueError, match="needs an ID"):
        load_documents(tmp_path)


# --- Index -----------------------------------------------------------------------------------


def test_index_is_built_once_and_uses_cosine_distance(config: IndexConfig) -> None:
    embeddings = WordEmbeddings()
    assert not index_status(config).ready

    store = open_index(config, embeddings)
    found = store.similarity_search_with_score("microwave", k=4)
    assert "microwave" in found[0][0].page_content.lower()
    # Cosine ignores length, so the same direction gives a distance near 0. Squared L2 would not.
    assert found[0][1] == pytest.approx(0, abs=0.01)
    assert [distance for _, distance in found] == sorted(distance for _, distance in found)

    open_index(config, embeddings)
    assert embeddings.document_calls == 1
    status = index_status(config)
    assert status.ready
    assert status.documents == len(load_documents())


def test_index_is_rebuilt_when_knowledge_model_or_size_changes(config: IndexConfig) -> None:
    embeddings = WordEmbeddings()
    open_index(config, embeddings)

    faq = config.knowledge_dir / "faq.md"
    faq.write_text(faq.read_text(encoding="utf-8") + "\n## New? {#faq-new}\nYes.", encoding="utf-8")
    assert not index_status(config).ready
    store = open_index(config, embeddings)
    assert embeddings.document_calls == 2
    assert store.get(ids=["faq-new"])["ids"] == ["faq-new"]

    other_model = IndexConfig(config.knowledge_dir, config.chroma_dir, model="other")
    open_index(other_model, embeddings)
    other_size = IndexConfig(config.knowledge_dir, config.chroma_dir, model="other", dimensions=5)
    open_index(other_size, embeddings)
    assert embeddings.document_calls == 4
    # Old versions are removed, so only the newest one is left.
    assert not index_status(other_model).ready
    assert index_status(other_size).ready


def test_interrupted_build_is_completed(config: IndexConfig) -> None:
    embeddings = WordEmbeddings()
    store = open_index(config, embeddings)
    store.delete(ids=["faq-payment"])
    assert not index_status(config).ready
    open_index(config, embeddings)
    assert index_status(config).ready


def test_index_status_reports_a_problem_instead_of_failing(tmp_path: Path) -> None:
    status = index_status(IndexConfig(tmp_path / "missing", tmp_path / "chroma", model="fake"))
    assert not status.ready
    assert status.message


# --- Checks on the answer --------------------------------------------------------------------

FRIDGE = RagSource(
    source=PRICE_LIST_FILE,
    item_id="price-refrigerator-cooling",
    text="Refrigerator cooling repair\nRefrigerator cooling problem repair: ₹499 onwards.",
    score=0.2,
)
MICROWAVE = RagSource(
    source=PRICE_LIST_FILE,
    item_id="price-microwave",
    text="Microwave repair\nMicrowave oven repair: ₹299 onwards.",
    score=0.25,
)
WARRANTY = RagSource(
    source="faq.md",
    item_id="faq-warranty",
    text="Is there a warranty?\nYes. A 30-day service warranty.",
    score=0.3,
)
FAR_AWAY = RagSource(source="faq.md", item_id="faq-payment", text="Cash or UPI.", score=0.9)
FOUND = [FRIDGE, MICROWAVE, WARRANTY]


def make_draft(text: str, matched: str | None = None, **changes: object) -> DraftAnswer:
    fields: dict[str, object] = {
        "asks_for_price": matched is not None,
        "price_topic": None,
        "matched_price_item_id": matched,
        "answerable": True,
        "source_ids": [matched or "faq-warranty"],
        "answer": text,
    }
    return DraftAnswer.model_validate(fields | changes)


FRIDGE_QUESTION = "How much is fridge cooling repair?"


@pytest.mark.parametrize(
    "text",
    [
        "Refrigerator cooling repair starts from ₹499.",
        "It starts at Rs. 499.",
        "It is 499 rupees onwards.",
        "Fridge cooling repair ₹499 se shuru hoti hai.",
        "फ्रिज कूलिंग की मरम्मत ₹499 से शुरू होती है।",
        "फ्रिज की मरम्मत ४९९ रुपये से शुरू होती है।",
    ],
)
def test_the_listed_price_is_allowed(text: str) -> None:
    draft = make_draft(text, "price-refrigerator-cooling")
    assert check_draft(FRIDGE_QUESTION, draft, FOUND) is None


@pytest.mark.parametrize(
    "text",
    [
        "It costs ₹799.",
        "It starts from ₹299.",  # The price of another item
        "It starts from ₹499 and can go up to ₹1,500.",
        "It starts from ₹499, usually 900.",
        "यह ७९९ रुपये है।",
        "It costs five hundred rupees.",
        "The price depends on the fault.",
    ],
)
def test_any_other_price_is_refused(text: str) -> None:
    draft = make_draft(text, "price-refrigerator-cooling")
    assert check_draft(FRIDGE_QUESTION, draft, FOUND) is not None


def test_price_question_without_a_matching_item_is_refused() -> None:
    draft = make_draft("The technician will tell you.", asks_for_price=True)
    assert check_draft("What about the price?", draft, FOUND) is not None
    # Python notices the price question even if the LLM says it is not one.
    draft = make_draft("The technician will tell you.", asks_for_price=False)
    assert check_draft("How much will the repair cost?", draft, FOUND) is not None


def test_matched_item_must_be_a_price_that_was_found() -> None:
    not_found = make_draft("It is ₹399.", "price-washing-machine", source_ids=["faq-warranty"])
    assert check_draft("Washing machine price?", not_found, FOUND) is not None
    not_a_price = make_draft("It is 30.", "faq-warranty")
    assert check_draft("Price?", not_a_price, FOUND) is not None


def test_sources_must_have_been_found() -> None:
    assert check_draft("Warranty?", make_draft("30 days."), FOUND) is None
    for ids in ([], ["faq-invented"], ["faq-warranty", "faq-invented"]):
        assert check_draft("Warranty?", make_draft("30 days.", source_ids=ids), FOUND) is not None


def test_amount_in_a_normal_answer_is_refused() -> None:
    assert check_draft("Warranty?", make_draft("30 days, for ₹99."), FOUND) is not None
    assert check_draft("Warranty?", make_draft("30 days, for 250."), FOUND) is not None


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("How much will the repair cost?", True),
        ("Fridge theek karne ka kitna lagega?", True),
        ("Kitna kharcha aayega?", True),
        ("रिपेयर में कितना खर्च आएगा?", True),
        ("कितने पैसे लगेंगे?", True),
        ("How much time does a visit take?", False),
        ("What are your service hours?", False),
        ("Is the inspection charge refundable?", False),
    ],
)
def test_price_questions_are_recognised(question: str, expected: bool) -> None:
    assert mentions_price(question) is expected


# --- answer_question -------------------------------------------------------------------------


@pytest.fixture
def fake_rag(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Replace search and Gemini. Tests change "found" and "draft"."""
    fake: dict[str, object] = {"found": [*FOUND, FAR_AWAY], "draft": make_draft("30 days.")}

    def fake_search(question: str) -> object:
        if isinstance(fake["found"], Exception):
            raise fake["found"]
        return fake["found"]

    def fake_write_draft(question: str, relevant: list[RagSource], language: str | None) -> object:
        fake["relevant"] = relevant
        if isinstance(fake["draft"], Exception):
            raise fake["draft"]
        return fake["draft"]

    monkeypatch.setattr(answer, "search", fake_search)
    monkeypatch.setattr(answer, "write_draft", fake_write_draft)
    return fake


def test_known_answer_keeps_all_sources(fake_rag: dict[str, object]) -> None:
    result = answer_question("Is there a warranty?")
    assert result.answered
    assert not result.needs_human
    assert [source.score for source in result.sources] == [0.2, 0.25, 0.3, 0.9]
    # The far source is shown for debugging, but Gemini never sees it.
    assert fake_rag["relevant"] == FOUND


def test_unknown_price_uses_the_wording_from_the_assignment(fake_rag: dict[str, object]) -> None:
    fake_rag["draft"] = make_draft(
        "", asks_for_price=True, answerable=False, price_topic="compressor replacement"
    )
    result = answer_question("How much does compressor replacement cost?")
    assert result.answer == (
        "I don't have the confirmed price for compressor replacement. "
        "I'll connect you with our service team."
    )
    assert not result.answered
    assert result.needs_human
    assert result.sources


def test_invented_price_never_reaches_the_customer(fake_rag: dict[str, object]) -> None:
    fake_rag["draft"] = make_draft(
        "It costs ₹4,999.", "price-refrigerator-cooling", price_topic="fridge ₹4999"
    )
    result = answer_question("How much is compressor replacement for my fridge?")
    assert result.needs_human
    assert result.matched_price_item_id is None
    assert not re.search(r"\d", result.answer)


def test_unrelated_question_is_refused_without_the_llm(fake_rag: dict[str, object]) -> None:
    fake_rag["found"] = [FAR_AWAY]
    result = answer_question("मौसम कैसा रहेगा?")
    assert "relevant" not in fake_rag
    assert result.needs_human
    assert "सर्विस टीम" in result.answer
    assert result.sources == [FAR_AWAY]


@pytest.mark.parametrize("failing_step", ["found", "draft"])
def test_errors_become_a_safe_handoff(fake_rag: dict[str, object], failing_step: str) -> None:
    fake_rag[failing_step] = RuntimeError("secret provider text")
    result = answer_question("Is there a warranty?")
    assert result.needs_human
    assert not result.answered
    assert "secret" not in result.answer
    assert "right now" in result.answer
    assert bool(result.sources) is (failing_step == "draft")


def test_empty_question_is_a_handoff(fake_rag: dict[str, object]) -> None:
    assert answer_question("  ").needs_human


def test_missing_key_is_a_handoff(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_key() -> None:
        raise ConfigError("GOOGLE_API_KEY is not set. Add it to .env.")

    monkeypatch.setattr(index, "GeminiEmbeddings", no_key)
    result = answer_question("Is there a warranty?")
    assert result.needs_human
    assert "right now" in result.answer
