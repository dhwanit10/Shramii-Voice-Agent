"""Quick answers to "is everything working?" for the console.

A database that is down needs up to 3 seconds to report it. So the answer is kept for a few
seconds and then checked again in the background, while the page keeps the last answer.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from threading import Lock, Thread

from app.config import ConfigError, get_settings
from app.db import mongo, outbox, postgres, seed
from app.db.common import DatabaseUnavailableError, HealthStatus
from app.db.outbox import DeliveryResult
from app.services import queries

logger = logging.getLogger(__name__)

FRESH_SECONDS = 5  # Use the last answer without checking again.
STALE_SECONDS = 60  # Too old to show. Wait for a new answer instead.


@dataclass(frozen=True)
class SystemStatus:
    """What works right now. Every message is safe to show and never names a host or a key."""

    postgres: HealthStatus
    mongo: HealthStatus
    google_ready: bool
    tracing_on: bool
    tracing_destination: str  # Such as "agent voice-agent (local)" or "project demo"
    service_date: date | None  # The date of the stored visits. None if there are none.
    expected_date: date  # Tomorrow in India
    tracing_problem: str | None = None  # A wrong setting that keeps tracing off

    @property
    def is_out_of_date(self) -> bool:
        return self.postgres.ok and self.service_date != self.expected_date


class _Cache:
    def __init__(self) -> None:
        self.lock = Lock()
        self.value: SystemStatus | None = None
        self.checked_at = 0.0
        self.refreshing = False


_cache = _Cache()


def get_status() -> SystemStatus:
    """Return the current status, usually without waiting."""
    age = time.monotonic() - _cache.checked_at
    if _cache.value is None or age > STALE_SECONDS:
        return check_now()
    if age > FRESH_SECONDS and not _cache.refreshing:
        _cache.refreshing = True
        Thread(target=_refresh, name="status-check", daemon=True).start()
    return _cache.value


def check_now() -> SystemStatus:
    """Check everything again and wait for the answer."""
    started = time.monotonic()
    with _cache.lock:
        # Another page may have finished the same check while this one was waiting.
        if _cache.value is None or _cache.checked_at < started:
            _cache.value = _check()
            _cache.checked_at = time.monotonic()
        return _cache.value


def _refresh() -> None:
    try:
        check_now()
    except Exception:
        logger.exception("The background status check failed.")
    finally:
        _cache.refreshing = False


def _check() -> SystemStatus:
    # Both at once, so two databases that are down cost 3 seconds and not 6.
    with ThreadPoolExecutor(max_workers=2) as pool:
        postgres_check = pool.submit(postgres.check_postgres)
        mongo_check = pool.submit(mongo.check_mongo)
        postgres_health, mongo_health = postgres_check.result(), mongo_check.result()

    service_date = None
    if postgres_health.ok:
        try:
            service_date = queries.service_date_status()["service_date"]
        except DatabaseUnavailableError as error:
            postgres_health = HealthStatus(False, str(error))
    try:
        settings = get_settings()
    except ConfigError:  # Both health checks already report this.
        return SystemStatus(
            postgres_health, mongo_health, False, False, "", service_date, seed.tomorrow()
        )
    return SystemStatus(
        postgres=postgres_health,
        mongo=mongo_health,
        google_ready=settings.google_configured,
        tracing_on=settings.tracing_enabled,
        tracing_destination=settings.langsmith_destination,
        service_date=service_date,
        expected_date=seed.tomorrow(),
        tracing_problem=settings.langsmith_agent_problem if settings.langsmith_tracing else None,
    )


def sync_documents() -> DeliveryResult:
    """Send documents that are waiting in PostgreSQL to MongoDB. Used after a person's change."""
    if _cache.value is not None and not _cache.value.mongo.ok:
        return DeliveryResult(0, 0, _cache.value.mongo.message)  # Do not wait for a timeout.
    return outbox.deliver_pending()
