"""Gemini embeddings: turns text into vectors, so that similar meanings are close together.

LangChain's GoogleGenerativeAIEmbeddings marks a text as a question or a document with
`task_type`. A live check showed that gemini-embedding-2 ignores it: the vectors are identical
with and without it. Google's advice for this model is a short prefix in the text instead, and
in our comparison that separated known from unknown questions better. So this class adds it.
"""

from google.genai import Client, types
from langchain_core.embeddings import Embeddings

from app.config import ConfigError, get_settings
from app.services.llm import MAX_ATTEMPTS, TIMEOUT_SECONDS

DIMENSIONS = 768
MAX_TEXTS_PER_REQUEST = 100

QUERY_PREFIX = "task: search result | query: "
DOCUMENT_PREFIX = "title: none | text: "


class GeminiEmbeddings(Embeddings):
    def __init__(self) -> None:
        settings = get_settings()
        if settings.google_api_key is None:
            raise ConfigError("GOOGLE_API_KEY is not set. Add it to .env.")
        self._model = settings.gemini_embedding_model
        self._client = Client(
            api_key=settings.google_api_key.get_secret_value(),
            http_options=types.HttpOptions(
                timeout=TIMEOUT_SECONDS * 1000,  # This library counts in milliseconds.
                retry_options=types.HttpRetryOptions(attempts=MAX_ATTEMPTS),
            ),
        )

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """The prefix is only sent to Gemini. Chroma stores the original text."""
        return self._embed([DOCUMENT_PREFIX + text for text in texts])

    def embed_query(self, text: str) -> list[float]:
        return self._embed([QUERY_PREFIX + text])[0]

    def _embed(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), MAX_TEXTS_PER_REQUEST):
            batch = texts[start : start + MAX_TEXTS_PER_REQUEST]
            # Each text needs its own Content. This model turns a plain list into one vector.
            contents: types.ContentListUnion = [
                types.Content(parts=[types.Part(text=text)]) for text in batch
            ]
            response = self._client.models.embed_content(
                model=self._model,
                contents=contents,
                config=types.EmbedContentConfig(output_dimensionality=DIMENSIONS),
            )
            vectors.extend(item.values or [] for item in response.embeddings or [])
        if len(vectors) != len(texts) or any(len(vector) != DIMENSIONS for vector in vectors):
            raise ValueError("Gemini returned an unexpected number or size of vectors.")
        return vectors
