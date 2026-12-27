"""Safe delivery of documents to MongoDB.

A document is saved in PostgreSQL in the same transaction as the booking change, then sent to
MongoDB. If MongoDB is down, the row stays undelivered and is sent on a later attempt.
"""

from typing import Any, NamedTuple

from bson.errors import BSONError
from pydantic_core import to_json
from pymongo.errors import ConnectionFailure, PyMongoError
from sqlalchemy import Connection, text

from app.config import ConfigError
from app.db import mongo
from app.db.common import DatabaseUnavailableError
from app.db.mongo import Document, MongoCollection
from app.db.postgres import transaction


class DeliveryResult(NamedTuple):
    delivered: int
    failed: int
    error: str | None  # The last problem, safe to show in the UI


def save_document(
    connection: Connection, collection: MongoCollection, call_id: str, document: Document
) -> None:
    """Queue a document for MongoDB inside the caller's transaction.

    Saving again for the same call replaces only the top-level fields given in `document`.
    """
    connection.execute(
        text("""
            INSERT INTO mongo_outbox (collection, call_id, document)
            VALUES (:collection, :call_id, CAST(:document AS jsonb))
            ON CONFLICT (collection, call_id) DO UPDATE SET
                document = mongo_outbox.document || EXCLUDED.document,
                attempts = 0,
                last_error = NULL,
                updated_at = now(),
                delivered_at = NULL
        """),
        {
            "collection": collection.value,
            "call_id": call_id,
            "document": to_json(document).decode(),
        },
    )


def deliver_pending(limit: int = 100) -> DeliveryResult:
    """Send waiting documents to MongoDB, oldest first. MongoDB problems are returned, not raised.

    Call this after the transaction that used save_document has been committed.
    """
    with transaction() as connection:
        outbox_ids = connection.scalars(
            text("""
                SELECT outbox_id FROM mongo_outbox
                WHERE delivered_at IS NULL ORDER BY outbox_id LIMIT :limit
            """),
            {"limit": limit},
        ).all()

    delivered = failed = 0
    last_error: str | None = None
    for outbox_id in outbox_ids:
        # One transaction per document, so one bad document does not undo the others.
        with transaction() as connection:
            # The lock stops a newer version being saved, and then marked as sent, by mistake.
            row = connection.execute(
                text("""
                    SELECT collection, call_id, document, created_at, updated_at
                    FROM mongo_outbox
                    WHERE outbox_id = :id AND delivered_at IS NULL
                    FOR UPDATE SKIP LOCKED
                """),
                {"id": outbox_id},
            ).one_or_none()
            if row is None:
                continue  # Another worker is sending it or already has.

            document = {"created_at": row.created_at, **row.document, "updated_at": row.updated_at}
            unreachable = False
            try:
                mongo.upsert_document(MongoCollection(row.collection), row.call_id, document)
            except (ConfigError, DatabaseUnavailableError) as error:
                unreachable, last_error = True, str(error)
            except (PyMongoError, BSONError) as error:
                unreachable = isinstance(error, ConnectionFailure)
                last_error = mongo.explain_mongo_error(error)
            else:
                delivered += 1
                connection.execute(
                    text("""
                        UPDATE mongo_outbox
                        SET delivered_at = now(), attempts = attempts + 1, last_error = NULL
                        WHERE outbox_id = :id
                    """),
                    {"id": outbox_id},
                )
                continue

            failed += 1
            connection.execute(
                text("""
                    UPDATE mongo_outbox SET attempts = attempts + 1, last_error = :error
                    WHERE outbox_id = :id
                """),
                {"id": outbox_id, "error": last_error},
            )
        if unreachable:
            break  # The rest would fail too, each after a 3-second wait.
    return DeliveryResult(delivered, failed, last_error)


def list_undelivered(collection: MongoCollection | None = None) -> list[dict[str, Any]]:
    """Return documents not yet in MongoDB, so the UI can show them as "sync pending"."""
    with transaction() as connection:
        rows = connection.execute(
            text("""
                SELECT collection, call_id, document, attempts, last_error, created_at
                FROM mongo_outbox
                WHERE delivered_at IS NULL
                  AND (CAST(:collection AS text) IS NULL OR collection = :collection)
                ORDER BY outbox_id
            """),
            {"collection": collection.value if collection else None},
        )
        return [dict(row) for row in rows.mappings()]
