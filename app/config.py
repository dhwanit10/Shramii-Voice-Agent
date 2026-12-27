"""Application settings, read from environment variables and the .env file."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from psycopg.conninfo import make_conninfo
from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

AppEnv = Literal["main", "test"]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CHROMA_DIR = PROJECT_ROOT / "chroma_db"

TIMEZONE = "Asia/Kolkata"
POSTGRES_SCHEMA = "shramii"
CONNECT_TIMEOUT_SECONDS = 3

# The only database names this project may create, change or clear.
DATABASE_NAMES: dict[AppEnv, str] = {"main": "shramii", "test": "shramii_test"}


class ConfigError(RuntimeError):
    """A setting is missing or invalid. The message never contains secret values."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # A blank line such as "GOOGLE_API_KEY=" counts as not set.
        extra="ignore",
        hide_input_in_errors=True,  # Keeps secret values out of validation errors.
    )

    app_env: AppEnv = "main"

    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "postgres"
    postgres_password: SecretStr | None = None
    postgres_db: str = DATABASE_NAMES["main"]
    postgres_test_db: str = DATABASE_NAMES["test"]
    postgres_sslmode: Literal[
        "disable", "allow", "prefer", "require", "verify-ca", "verify-full"
    ] = "disable"

    mongodb_uri: SecretStr | None = None
    mongodb_db: str = DATABASE_NAMES["main"]
    mongodb_test_db: str = DATABASE_NAMES["test"]

    google_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-2"

    # Pause after each batch call that uses Gemini, for keys with a low limit per minute.
    batch_pause_seconds: float = Field(default=2, ge=0, le=60)

    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "shramii-voice-agent"
    langsmith_endpoint: str = "https://api.smith.langchain.com"

    @property
    def postgres_database(self) -> str:
        return self.postgres_test_db if self.app_env == "test" else self.postgres_db

    @property
    def mongo_database(self) -> str:
        return self.mongodb_test_db if self.app_env == "test" else self.mongodb_db

    @property
    def google_configured(self) -> bool:
        return self.google_api_key is not None

    @property
    def langsmith_configured(self) -> bool:
        return self.langsmith_api_key is not None

    @property
    def tracing_enabled(self) -> bool:
        return self.langsmith_tracing and self.langsmith_configured

    def check_database_names(self) -> None:
        """Stop before touching any database that does not belong to this project."""
        expected = DATABASE_NAMES[self.app_env]
        suffix = "_TEST_DB" if self.app_env == "test" else "_DB"
        for variable, name in (
            (f"POSTGRES{suffix}", self.postgres_database),
            (f"MONGODB{suffix}", self.mongo_database),
        ):
            if name != expected:
                raise ConfigError(f"{variable} must be '{expected}'. Refusing to use another name.")

    def sqlalchemy_url(self) -> URL:
        """Build the SQLAlchemy URL. Printing a URL object hides the password."""
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self._postgres_password(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_database,
            query={
                "sslmode": self.postgres_sslmode,
                "connect_timeout": str(CONNECT_TIMEOUT_SECONDS),
                "options": f"-c search_path={POSTGRES_SCHEMA}",
            },
        )

    def psycopg_conninfo(self, database: str | None = None) -> str:
        """Build the psycopg connection string. It holds the password, so never print it."""
        return make_conninfo(
            host=self.postgres_host,
            port=self.postgres_port,
            user=self.postgres_user,
            password=self._postgres_password(),
            dbname=database or self.postgres_database,
            sslmode=self.postgres_sslmode,
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            options=f"-c search_path={POSTGRES_SCHEMA}",
        )

    def mongo_uri(self) -> str:
        """Return the MongoDB URI. It holds the password, so never print it."""
        if self.mongodb_uri is None:
            raise ConfigError("MONGODB_URI is not set. Add it to .env.")
        return self.mongodb_uri.get_secret_value()

    def _postgres_password(self) -> str:
        if self.postgres_password is None:
            raise ConfigError("POSTGRES_PASSWORD is not set. Add it to .env.")
        return self.postgres_password.get_secret_value()


def get_settings(app_env: AppEnv | None = None) -> Settings:
    """Return cached settings.

    Without an argument, the APP_ENV environment variable decides (main or test).
    """
    return _load_settings(app_env or os.environ.get("APP_ENV") or "main")


@lru_cache
def _load_settings(app_env: str) -> Settings:
    try:
        return Settings.model_validate({"app_env": app_env})
    except ValidationError as error:
        names = sorted({str(item["loc"][0]).upper() for item in error.errors()})
        raise ConfigError(f"Invalid value for: {', '.join(names)}. Check .env.") from None


def export_langsmith_environment(settings: Settings | None = None) -> bool:
    """Copy the LangSmith settings to os.environ, where LangChain looks for them.

    Call this once at startup, before any LangChain code runs. Returns True if tracing is on.
    """
    settings = settings or get_settings()
    if settings.langsmith_api_key is None or not settings.langsmith_tracing:
        # Explicitly off, so LangChain does not try to send traces without a key.
        os.environ["LANGSMITH_TRACING"] = "false"
        return False

    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key.get_secret_value()
    os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
    os.environ["LANGSMITH_ENDPOINT"] = settings.langsmith_endpoint
    return True
