"""MongoDB connection, indexes, saving, queries and health check."""

from datetime import datetime
from enum import StrEnum
from functools import lru_cache
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database
from pymongo.errors import ConfigurationError, ConnectionFailure, OperationFailure, PyMongoError

from app.config import CONNECT_TIMEOUT_SECONDS, AppEnv, ConfigError, get_settings
from app.db.common import DatabaseUnavailableError, HealthStatus
from app.schemas import HandoffStatus

Document = dict[str, Any]


class MongoCollection(StrEnum):
    """Each collection holds one document per call, identified by call_id."""

    CALL_TRANSCRIPTS = "call_transcripts"
    EXTRACTED_DETAILS = "extracted_details"
    # Holds the decision and an "execution_logs" list with one entry per graph node.
    AGENT_DECISION_LOGS = "agent_decision_logs"
    HUMAN_HANDOFF_CASES = "human_handoff_cases"


def get_mongo_database(app_env: AppEnv | None = None) -> Database[Document]:
    settings = get_settings(app_env)
    settings.check_database_names()
    try:
        return _get_client(settings.app_env)[settings.mongo_database]
    except PyMongoError as error:
        raise DatabaseUnavailableError(explain_mongo_error(error)) from None


@lru_cache
def _get_client(app_env: AppEnv) -> MongoClient[Document]:
    timeout = CONNECT_TIMEOUT_SECONDS * 1000
    return MongoClient(
        get_settings(app_env).mongo_uri(),
        serverSelectionTimeoutMS=timeout,
        connectTimeoutMS=timeout,
        socketTimeoutMS=timeout,
        tz_aware=True,
    )


def ensure_indexes(app_env: AppEnv | None = None) -> None:
    """Create the indexes. MongoDB creates a missing collection at the same time."""
    database = get_mongo_database(app_env)
    try:
        for collection in MongoCollection:
            database[collection].create_index("call_id", unique=True)
            database[collection].create_index("customer_id")
        database[MongoCollection.HUMAN_HANDOFF_CASES].create_index(
            [("status", ASCENDING), ("priority", DESCENDING), ("created_at", ASCENDING)]
        )
    except PyMongoError as error:
        raise DatabaseUnavailableError(explain_mongo_error(error)) from None


def upsert_document(collection: MongoCollection, call_id: str, document: Document) -> None:
    """Create or update the document for one call. Running it twice gives the same result."""
    fields = {
        # Dates arrive as text from the outbox. MongoDB should store them as real dates.
        key: datetime.fromisoformat(value)
        if key.endswith("_at") and isinstance(value, str)
        else value
        for key, value in document.items()
        if key != "call_id"
    }
    get_mongo_database()[collection].update_one({"call_id": call_id}, {"$set": fields}, upsert=True)


def get_document(collection: MongoCollection, call_id: str) -> Document | None:
    try:
        return get_mongo_database()[collection].find_one({"call_id": call_id}, {"_id": False})
    except PyMongoError as error:
        raise DatabaseUnavailableError(explain_mongo_error(error)) from None


def find_human_cases(status: HandoffStatus | None = None) -> list[Document]:
    """Return every case sent to a human, urgent first, then oldest first."""
    query = {"status": status.value} if status else {}
    # "urgent" comes after "normal" in the alphabet, so descending order puts it first.
    order = [("priority", DESCENDING), ("created_at", ASCENDING)]
    try:
        cases = get_mongo_database()[MongoCollection.HUMAN_HANDOFF_CASES]
        return list(cases.find(query, {"_id": False}).sort(order))
    except PyMongoError as error:
        raise DatabaseUnavailableError(explain_mongo_error(error)) from None


def clear_collections(app_env: AppEnv | None = None) -> None:
    """Delete all documents in this project's four collections. Indexes are kept."""
    database = get_mongo_database(app_env)
    try:
        for collection in MongoCollection:
            database[collection].delete_many({})
    except PyMongoError as error:
        raise DatabaseUnavailableError(explain_mongo_error(error)) from None


def check_mongo(app_env: AppEnv | None = None) -> HealthStatus:
    try:
        get_mongo_database(app_env).command("ping")
    except (ConfigError, DatabaseUnavailableError) as error:
        return HealthStatus(False, str(error))
    except PyMongoError as error:
        return HealthStatus(False, explain_mongo_error(error))
    return HealthStatus(True, "MongoDB is connected.")


def explain_mongo_error(error: Exception) -> str:
    """Return a fixed message, because the original error text can name the host and user."""
    if isinstance(error, OperationFailure):
        if error.code in (18, 8000):  # Wrong login: 18 on MongoDB, 8000 on Atlas.
            return "MongoDB rejected the login. Check the user and password in MONGODB_URI."
        return f"MongoDB refused the operation (error code {error.code})."
    if isinstance(error, ConnectionFailure):
        return "MongoDB is not reachable. On Atlas, check that your IP address is allowed."
    if isinstance(error, ConfigurationError):
        return "MONGODB_URI is not valid or its host name was not found."
    return f"MongoDB failed ({type(error).__name__})."
