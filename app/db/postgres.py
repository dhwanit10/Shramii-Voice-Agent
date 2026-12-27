"""PostgreSQL connection, transactions, schema setup and health check."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import OperationalError

from app.config import AppEnv, ConfigError, get_settings
from app.db.common import DatabaseUnavailableError, HealthStatus

SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def get_engine(app_env: AppEnv | None = None) -> Engine:
    """Return the shared engine. Creating it does not open a connection."""
    return _build_engine(get_settings(app_env).app_env)


@lru_cache
def _build_engine(app_env: AppEnv) -> Engine:
    settings = get_settings(app_env)
    settings.check_database_names()
    # Pre-ping replaces connections that went stale, for example after a database restart.
    return create_engine(settings.sqlalchemy_url(), pool_pre_ping=True, pool_timeout=10)


@contextmanager
def transaction(app_env: AppEnv | None = None) -> Iterator[Connection]:
    """Open a transaction: commit at the end, or roll back if an error is raised."""
    try:
        connection = get_engine(app_env).connect()
    except OperationalError as error:
        raise DatabaseUnavailableError(_explain(error)) from None
    with connection, connection.begin():
        yield connection


def check_postgres(app_env: AppEnv | None = None) -> HealthStatus:
    try:
        with transaction(app_env) as connection:
            ready = connection.scalar(text("SELECT to_regclass('shramii.visits') IS NOT NULL"))
    except (ConfigError, DatabaseUnavailableError) as error:
        return HealthStatus(False, str(error))
    if not ready:
        return HealthStatus(False, "PostgreSQL has no tables yet. Run: python -m scripts.init_db")
    return HealthStatus(True, "PostgreSQL is connected.")


def create_database_if_missing(app_env: AppEnv | None = None) -> bool:
    """Create the project database. Returns True if it was created now."""
    settings = get_settings(app_env)
    settings.check_database_names()
    name = settings.postgres_database
    try:
        # CREATE DATABASE needs autocommit and a connection to a database that already exists.
        with psycopg.connect(settings.psycopg_conninfo("postgres"), autocommit=True) as connection:
            found = connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", [name])
            if found.fetchone():
                return False
            # UTF8 is set explicitly because Hindi text fails in some Windows default encodings.
            connection.execute(
                sql.SQL("CREATE DATABASE {} ENCODING 'UTF8' TEMPLATE template0").format(
                    sql.Identifier(name)
                )
            )
            return True
    except psycopg.OperationalError as error:
        raise DatabaseUnavailableError(_explain(error)) from None


def apply_schema(app_env: AppEnv | None = None) -> None:
    """Create any missing tables, indexes and triggers."""
    with transaction(app_env) as connection:
        connection.exec_driver_sql(SCHEMA_FILE.read_text(encoding="utf-8"))


def _explain(error: Exception) -> str:
    """Return a fixed message, because the original error text can name the host and user."""
    details = str(error).lower()
    if "password" in details or "authentication" in details:
        return "PostgreSQL rejected the login. Check POSTGRES_USER and POSTGRES_PASSWORD."
    if "database" in details and "does not exist" in details:
        return "The PostgreSQL database does not exist yet. Run: python -m scripts.init_db"
    return "PostgreSQL is not reachable. Check that it is running and check POSTGRES_HOST and PORT."
