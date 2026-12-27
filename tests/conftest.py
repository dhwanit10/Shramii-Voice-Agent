"""Shared test setup. Every test uses the shramii_test databases."""

import os

# Set before the app is imported, so no test can open the main databases.
os.environ["APP_ENV"] = "test"

import pytest

from app.config import ConfigError, get_settings
from app.db import mongo, postgres, seed
from app.db.common import DatabaseUnavailableError


def pytest_configure() -> None:
    """Refuse to run at all unless both database names end in _test."""
    try:
        settings = get_settings()
    except ConfigError as error:
        raise pytest.UsageError(str(error)) from None
    for name in (settings.postgres_database, settings.mongo_database):
        if not name.endswith("_test"):
            raise pytest.UsageError("Tests only run on databases whose names end in _test.")


@pytest.fixture(scope="session")
def test_databases() -> None:
    """Create the test databases once. Skip the test if one cannot be reached."""
    try:
        postgres.create_database_if_missing()
        postgres.apply_schema()
        mongo.ensure_indexes()
    except (ConfigError, DatabaseUnavailableError) as error:
        pytest.skip(f"Database not available: {error}")


@pytest.fixture
def fresh_db(test_databases: None) -> None:
    """Give the test a clean copy of the demo data in both databases."""
    seed.reset_demo_data()
