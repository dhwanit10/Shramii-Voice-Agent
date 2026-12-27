"""Loads the Markdown files in data/knowledge/ and splits them into small documents."""

import re
from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from app.config import PROJECT_ROOT

KNOWLEDGE_DIR = PROJECT_ROOT / "data" / "knowledge"
PRICE_LIST_FILE = "price_list.md"

CHUNK_SIZE = 600
CHUNK_OVERLAP = 80

# Every section heading ends with its ID, for example: ## Microwave repair {#price-microwave}
HEADING_WITH_ID = re.compile(r"^(?P<title>.+?)\s*\{#(?P<item_id>[a-z0-9-]+)\}$")


def knowledge_files(folder: Path = KNOWLEDGE_DIR) -> list[Path]:
    files = sorted(folder.glob("*.md"))
    if not files:
        raise FileNotFoundError(f"No knowledge files found in {folder}")
    return files


def load_documents(folder: Path = KNOWLEDGE_DIR) -> list[Document]:
    """Return one document per section, or several if a section is long.

    Each document's `id` is unique. Its metadata holds the file name and the section's `item_id`.
    """
    by_heading = MarkdownHeaderTextSplitter([("#", "page"), ("##", "heading")])
    by_length = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)

    documents: list[Document] = []
    seen_ids: set[str] = set()
    for path in knowledge_files(folder):
        for section in by_heading.split_text(path.read_text(encoding="utf-8")):
            heading = section.metadata.get("heading")
            if heading is None:
                continue  # The introduction above the first section.
            match = HEADING_WITH_ID.match(heading)
            if match is None:
                raise ValueError(f"{path.name}: the heading '{heading}' needs an ID like {{#id}}")
            title, item_id = match["title"], match["item_id"]
            if item_id in seen_ids:
                raise ValueError(f"{path.name}: the ID '{item_id}' is used twice")
            seen_ids.add(item_id)

            for number, piece in enumerate(by_length.split_text(section.page_content), start=1):
                documents.append(
                    Document(
                        id=item_id if number == 1 else f"{item_id}-part-{number}",
                        # The title is part of the text, so a search can match it.
                        page_content=f"{title}\n{piece}",
                        metadata={"source": path.name, "item_id": item_id},
                    )
                )
    return documents
