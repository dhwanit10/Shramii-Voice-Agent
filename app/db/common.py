"""Small types shared by the PostgreSQL and MongoDB modules."""

from typing import NamedTuple


class DatabaseUnavailableError(RuntimeError):
    """A database cannot be reached. The message is safe to show in the UI."""


class HealthStatus(NamedTuple):
    ok: bool
    message: str
