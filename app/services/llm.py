"""The Gemini chat model, and safe wording for errors from Google."""

from functools import lru_cache

from langchain_google_genai import ChatGoogleGenerativeAI

from app.config import ConfigError, get_settings

TIMEOUT_SECONDS = 20
MAX_ATTEMPTS = 2  # The first try plus one retry.


@lru_cache
def get_chat_model() -> ChatGoogleGenerativeAI:
    """Return the shared chat model. Raise ConfigError if there is no API key."""
    settings = get_settings()
    if settings.google_api_key is None:
        raise ConfigError("GOOGLE_API_KEY is not set. Add it to .env.")
    return ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        api_key=settings.google_api_key,
        thinking_level="minimal",
        timeout=TIMEOUT_SECONDS,
        max_retries=MAX_ATTEMPTS,
    )


def describe_error(error: BaseException) -> str:
    """Describe an error in our own words.

    The provider's message is never repeated, because it could contain a key or customer text.
    """
    if isinstance(error, ConfigError):
        return str(error)  # Written by this project, so it is safe.

    text = _full_text(error)
    status = _status_code(error)
    if status == 429:
        if "PerDay" in text:
            return "Gemini's daily request limit is used up."
        return "Gemini's request limit was reached. Try again in a minute."
    if status in (401, 403) or "API_KEY_INVALID" in text:
        return "Gemini rejected the API key. Check GOOGLE_API_KEY."
    if status == 404:
        return "Gemini does not know this model name. Check the GEMINI_* settings."
    if status in (408, 504) or "timeout" in text.lower() or "timed out" in text.lower():
        return "Gemini took too long to answer."
    if status is not None:
        return f"Gemini returned error {status}."
    return f"The AI step failed ({type(error).__name__})."


def _error_chain(error: BaseException) -> list[BaseException]:
    """LangChain wraps Google's errors, so the useful one may be a cause further down."""
    chain: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and current not in chain:
        chain.append(current)
        current = current.__cause__ or current.__context__
    return chain


def _full_text(error: BaseException) -> str:
    return " ".join(f"{type(item).__name__}: {item}" for item in _error_chain(error))


def _status_code(error: BaseException) -> int | None:
    for item in _error_chain(error):
        code = getattr(item, "code", None) or getattr(item, "status_code", None)
        if isinstance(code, int):
            return code
    return None
