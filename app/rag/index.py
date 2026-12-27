"""The Chroma search index. It is saved in CHROMA_DIR and rebuilt when something changes.

The collection name contains a fingerprint of the knowledge files and embedding settings.
If any of them changes, the name changes too, so an outdated index can never be used.
"""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Literal

import chromadb
from chromadb.api import ClientAPI
from chromadb.config import Settings as ChromaSettings
from langchain_chroma import Chroma
from langchain_core.embeddings import Embeddings
from pydantic import BaseModel

from app.config import CHROMA_DIR, get_settings
from app.rag import knowledge
from app.rag.embeddings import DIMENSIONS, DOCUMENT_PREFIX, QUERY_PREFIX, GeminiEmbeddings
from app.services.llm import describe_error

Metric = Literal["cosine", "l2", "ip"]
METRIC: Metric = "cosine"
COLLECTION_PREFIX = "shramii-"

# Streamlit runs several threads. Only one of them may build the index.
_build_lock = Lock()


@dataclass(frozen=True)
class IndexConfig:
    """Everything that decides what is in the index."""

    knowledge_dir: Path = knowledge.KNOWLEDGE_DIR
    chroma_dir: Path = CHROMA_DIR
    model: str = field(default_factory=lambda: get_settings().gemini_embedding_model)
    dimensions: int = DIMENSIONS
    metric: Metric = METRIC

    def collection_name(self) -> str:
        parts: list[str | int] = [
            self.model,
            self.dimensions,
            self.metric,
            QUERY_PREFIX,
            DOCUMENT_PREFIX,
            knowledge.CHUNK_SIZE,
            knowledge.CHUNK_OVERLAP,
        ]
        for path in knowledge.knowledge_files(self.knowledge_dir):
            parts += [path.name, path.read_text(encoding="utf-8")]
        fingerprint = hashlib.sha256(json.dumps(parts).encode()).hexdigest()
        return COLLECTION_PREFIX + fingerprint[:16]


class IndexStatus(BaseModel):
    """What the UI shows about the index."""

    ready: bool
    message: str
    documents: int = 0
    embedding_model: str
    dimensions: int = DIMENSIONS
    metric: str = METRIC


def open_index(
    config: IndexConfig | None = None,
    embeddings: Embeddings | None = None,
    *,
    rebuild: bool = False,
) -> Chroma:
    """Open the index, building it first if it is missing, outdated or incomplete."""
    config = config or IndexConfig()
    with _build_lock:
        client = _chroma_client(config.chroma_dir)
        name = config.collection_name()
        documents = knowledge.load_documents(config.knowledge_dir)

        if rebuild and name in _collection_names(client):
            client.delete_collection(name)

        store = Chroma(
            client=client,
            collection_name=name,
            embedding_function=embeddings or GeminiEmbeddings(),
            # Chroma's default is squared L2, so cosine must be set here.
            collection_configuration={"hnsw": {"space": config.metric}},
        )
        if client.get_collection(name).count() != len(documents):
            # The same IDs replace each other, so an interrupted build can simply run again.
            store.add_documents(documents, ids=[str(document.id) for document in documents])

        # Remove old versions only after the new one is complete.
        for old_name in _collection_names(client):
            if old_name.startswith(COLLECTION_PREFIX) and old_name != name:
                client.delete_collection(old_name)
        return store


def index_status(config: IndexConfig | None = None) -> IndexStatus:
    """Report the state of the index. This never calls Gemini, never builds and never fails."""
    model = config.model if config else get_settings().gemini_embedding_model
    try:
        config = config or IndexConfig()
        expected = len(knowledge.load_documents(config.knowledge_dir))
        count = 0
        if config.chroma_dir.exists():
            client = _chroma_client(config.chroma_dir)
            name = config.collection_name()
            if name in _collection_names(client):
                count = client.get_collection(name).count()
    except Exception as error:  # A status panel must not crash the page.
        return IndexStatus(ready=False, message=describe_error(error), embedding_model=model)

    if count == expected:
        message = "The search index is ready."
    else:
        message = "The search index is built when the first question is asked."
    return IndexStatus(
        ready=count == expected, message=message, documents=count, embedding_model=model
    )


def _chroma_client(folder: Path) -> ClientAPI:
    return chromadb.PersistentClient(
        path=str(folder), settings=ChromaSettings(anonymized_telemetry=False)
    )


def _collection_names(client: ClientAPI) -> list[str]:
    return [collection.name for collection in client.list_collections()]
