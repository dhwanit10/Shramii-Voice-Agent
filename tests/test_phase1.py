"""Phase 1: settings, seed data, database rules and MongoDB delivery."""

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from langsmith.address import agent_address, resolve_destination
from pydantic import ValidationError
from pymongo.errors import ServerSelectionTimeoutError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app import config
from app.config import PROJECT_ROOT, ConfigError, Settings, get_settings
from app.db import mongo, outbox, postgres, seed
from app.db.mongo import MongoCollection
from app.schemas import (
    CustomerInput,
    Decision,
    DecisionResult,
    HandoffCase,
    HandoffStatus,
    InputType,
    Priority,
    RepairDetails,
    Slot,
    VisitStatus,
)

CASES = MongoCollection.HUMAN_HANDOFF_CASES


def count(table: str) -> int:
    with postgres.transaction() as connection:
        return connection.scalar(text(f"SELECT count(*) FROM {table}")) or 0


def make_case(call_id: str, priority: Priority = Priority.NORMAL) -> HandoffCase:
    return HandoffCase(
        call_id=call_id,
        customer_id="C104",
        customer_name="Neha Verma",
        visit_id=4,
        priority=priority,
        reason="Customer reported a burning smell.",
        next_action="Call the customer now.",
    )


def queue_case(case: HandoffCase) -> None:
    with postgres.transaction() as connection:
        outbox.save_document(connection, CASES, case.call_id, case.model_dump())


# --- Settings and models (no database needed) ---


@pytest.fixture
def clean_settings_cache() -> Iterator[None]:
    config._load_settings.cache_clear()
    yield
    config._load_settings.cache_clear()


def test_connection_settings_never_show_the_password() -> None:
    settings = Settings.model_validate(
        {"app_env": "test", "postgres_password": "p@ss:word", "mongodb_uri": "mongodb://u:hidden@h"}
    )
    url = settings.sqlalchemy_url()
    assert url.drivername == "postgresql+psycopg"
    assert url.database == "shramii_test"
    assert url.query["connect_timeout"] == "3"
    assert "search_path=shramii" in str(url.query["options"])
    assert "search_path=shramii" in settings.psycopg_conninfo()
    shown = f"{url} {url!r} {settings!r}"
    assert "p@ss" not in shown
    assert "p%40ss" not in shown
    assert "hidden" not in shown


def test_missing_password_names_the_variable() -> None:
    settings = Settings.model_validate({"postgres_password": None})
    with pytest.raises(ConfigError, match="POSTGRES_PASSWORD"):
        settings.sqlalchemy_url()


LANGSMITH_VARIABLES = (
    "LANGSMITH_TRACING",
    "LANGSMITH_API_KEY",
    "LANGSMITH_ENDPOINT",
    "LANGSMITH_WORKSPACE_ID",
    *config.AGENT_VARIABLES,
    *config.PROJECT_VARIABLES,
)


@pytest.fixture
def langsmith_variables(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give every variable an old value, and restore the real ones after the test."""
    with monkeypatch.context() as patch:
        for name in LANGSMITH_VARIABLES:
            patch.setenv(name, "")
        for name in config.PROJECT_VARIABLES:
            patch.setenv(name, "old-project")
        yield
    config._forget_langsmith_values()


def langsmith_settings(**changes: object) -> Settings:
    """Settings that never use the LangSmith values of the real .env file."""
    values = {
        "langsmith_tracing": True,
        "langsmith_api_key": "fake",
        "langsmith_project": "demo",
        "langsmith_agent_id": None,
        "langsmith_agent_environment": None,
        "langsmith_workspace_id": None,
    }
    return Settings.model_validate(values | changes)


@pytest.mark.usefixtures("langsmith_variables")
def test_langsmith_is_exported_only_with_tracing_and_a_key() -> None:
    assert config.export_langsmith_environment(langsmith_settings(langsmith_api_key=None)) is False
    assert os.environ["LANGSMITH_TRACING"] == "false"

    assert config.export_langsmith_environment(langsmith_settings()) is True
    assert os.environ["LANGSMITH_TRACING"] == "true"
    assert os.environ["LANGSMITH_API_KEY"] == "fake"
    assert resolve_destination() == ("demo", None)


@pytest.mark.usefixtures("langsmith_variables")
def test_an_agent_replaces_every_project_variable() -> None:
    # LangSmith has already read and remembered the old project here.
    assert resolve_destination() == ("old-project", None)
    settings = langsmith_settings(
        langsmith_agent_id="voice-agent",
        langsmith_agent_environment="Local",
        langsmith_workspace_id="workspace-1",
    )
    assert config.export_langsmith_environment(settings) is True
    assert not set(config.PROJECT_VARIABLES) & set(os.environ)
    assert os.environ["LANGSMITH_AGENT_ID"] == "voice-agent"
    assert os.environ["LANGSMITH_AGENT_ENVIRONMENT"] == "local"
    assert os.environ["LANGSMITH_WORKSPACE_ID"] == "workspace-1"
    # The SDK itself accepts this environment and sees no conflict.
    assert resolve_destination() == (None, agent_address("voice-agent", "local"))
    assert settings.langsmith_destination == "agent voice-agent (local)"


@pytest.mark.usefixtures("langsmith_variables")
@pytest.mark.parametrize(
    "agent_id, environment, message",
    [
        ("voice-agent", None, "LANGSMITH_AGENT_ENVIRONMENT is not"),
        (None, "local", "LANGSMITH_AGENT_ID is not"),
        ("Voice Agent", "local", "LANGSMITH_AGENT_ID must be"),
        ("voice-agent", "laptop", "LANGSMITH_AGENT_ENVIRONMENT must be one of"),
    ],
)
def test_wrong_agent_settings_only_turn_tracing_off(
    agent_id: str | None, environment: str | None, message: str
) -> None:
    settings = langsmith_settings(
        langsmith_agent_id=agent_id, langsmith_agent_environment=environment
    )
    assert message in (settings.langsmith_agent_problem or "")
    assert settings.tracing_enabled is False
    assert config.export_langsmith_environment(settings) is False
    assert os.environ["LANGSMITH_TRACING"] == "false"


@pytest.mark.usefixtures("langsmith_variables")
def test_empty_agent_values_count_as_not_set(tmp_path: Path) -> None:
    env_file = tmp_path / "example.env"
    env_file.write_text(
        "LANGSMITH_AGENT_ID=\nLANGSMITH_AGENT_ENVIRONMENT=\nLANGSMITH_WORKSPACE_ID=\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=env_file)
    assert settings.langsmith_agent_id is None
    assert settings.langsmith_workspace_id is None
    assert settings.langsmith_agent is None
    assert settings.langsmith_agent_problem is None


def test_reset_refuses_other_database_names(
    monkeypatch: pytest.MonkeyPatch, clean_settings_cache: None
) -> None:
    monkeypatch.setenv("POSTGRES_TEST_DB", "someone_elses_data")
    with pytest.raises(ConfigError, match="POSTGRES_TEST_DB"):
        seed.reset_demo_data("test")


def test_reset_refuses_other_mongo_names(
    monkeypatch: pytest.MonkeyPatch, clean_settings_cache: None
) -> None:
    monkeypatch.setenv("MONGODB_TEST_DB", "someone_elses_data")
    with pytest.raises(ConfigError, match="MONGODB_TEST_DB"):
        seed.reset_demo_data("test")


def test_models_follow_the_contract() -> None:
    assert list(RepairDetails.model_fields) == [
        "appliance",
        "problem",
        "landmark",
        "preferred_slot",
        "language",
        "is_clear",
        "is_urgent",
        "needs_human",
        "reason",
    ]
    assert CustomerInput(type=InputType.NO_ANSWER).value is None
    with pytest.raises(ValidationError):
        CustomerInput(type=InputType.DTMF)
    result = DecisionResult(customer_id="C101", decision=Decision.SCHEDULED, reason="Two\nlines")
    assert result.reason == "Two lines"


# --- Health and seed data ---


def test_both_databases_are_healthy(fresh_db: None) -> None:
    assert postgres.check_postgres().ok
    assert mongo.check_mongo().ok


def test_seed_counts_and_layout(fresh_db: None) -> None:
    assert count("visits") == 10
    assert count("technicians") == 3
    assert count("waiting_list") == 4
    assert count("customers") == 14

    with postgres.transaction() as connection:
        booked = connection.execute(
            text("""
                SELECT s.slot, s.technician_id, v.customer_id
                FROM technician_schedule s JOIN visits v USING (visit_id)
            """)
        ).all()
        waiting = connection.execute(
            text("SELECT customer_id, preferred_slot FROM waiting_list ORDER BY waiting_since")
        ).all()
        assert seed.get_service_date(connection) == seed.tomorrow()

    # Written out here, not read from seed.py, so a wrong seed layout fails.
    assert {tuple(row) for row in booked} == {
        ("09:00-11:00", "T1", "C101"),
        ("09:00-11:00", "T2", "C102"),
        ("09:00-11:00", "T3", "C103"),
        ("11:00-13:00", "T1", "C104"),
        ("11:00-13:00", "T2", "C106"),
        ("11:00-13:00", "T3", "C107"),
        ("14:00-16:00", "T1", "C105"),
        ("14:00-16:00", "T2", "C108"),
        ("16:00-18:00", "T1", "C109"),
        ("16:00-18:00", "T2", "C110"),
    }
    assert [tuple(row) for row in waiting] == [
        ("C111", "09:00-11:00"),
        ("C112", "11:00-13:00"),
        ("C113", "09:00-11:00"),
        ("C114", "11:00-13:00"),
    ]


def test_setup_can_run_again_without_changing_data(fresh_db: None) -> None:
    with postgres.transaction() as connection:
        connection.execute(text("UPDATE visits SET status = 'confirmed' WHERE visit_id = 1"))
    postgres.apply_schema()
    assert seed.seed_if_empty() is False
    assert count("visits WHERE status = 'confirmed'") == 1


def test_reset_restores_the_demo_data(fresh_db: None) -> None:
    queue_case(make_case("call-reset"))
    outbox.deliver_pending()
    assert len(mongo.find_human_cases()) == 1
    seed.reset_demo_data()
    assert mongo.find_human_cases() == []
    assert count("mongo_outbox") == 0
    assert count("visits") == 10


def test_reset_clears_langgraph_checkpoints(fresh_db: None) -> None:
    conninfo = get_settings().psycopg_conninfo()
    with PostgresSaver.from_conn_string(conninfo) as saver:
        saver.setup()
    with psycopg.connect(conninfo) as connection:
        connection.execute(
            "INSERT INTO checkpoints (thread_id, checkpoint_id, checkpoint) VALUES ('t', 'c', '{}')"
        )
    # The schema name proves that LangGraph's tables are created beside ours, not in public.
    assert count("shramii.checkpoints") == 1
    seed.reset_demo_data()
    assert count("shramii.checkpoints") == 0


# --- Rules enforced by PostgreSQL ---


def test_duplicate_slot_is_rejected(fresh_db: None) -> None:
    with postgres.transaction() as connection:
        # Free visit 2, so only the technician's slot can clash.
        connection.execute(
            text("""
                UPDATE technician_schedule SET status = 'released', released_at = now()
                WHERE visit_id = 2
            """)
        )
    with (
        pytest.raises(IntegrityError, match="one_active_visit_per_technician_slot"),
        postgres.transaction() as connection,
    ):
        connection.execute(
            text("""
                INSERT INTO technician_schedule (technician_id, visit_id, service_date, slot)
                VALUES ('T1', 2, :day, :slot)
            """),
            {"day": seed.tomorrow(), "slot": Slot.SLOT_09.value},
        )


def test_second_active_place_for_a_visit_is_rejected(fresh_db: None) -> None:
    with (
        pytest.raises(IntegrityError, match="one_active_place_per_visit"),
        postgres.transaction() as connection,
    ):
        connection.execute(
            text("""
                INSERT INTO technician_schedule (technician_id, visit_id, service_date, slot)
                VALUES ('T3', 1, :day, :slot)
            """),
            {"day": seed.tomorrow(), "slot": Slot.SLOT_14.value},
        )


def test_second_active_visit_for_a_customer_is_rejected(fresh_db: None) -> None:
    insert = text("""
        INSERT INTO visits (customer_id, service_date, appliance) VALUES ('C101', :day, 'microwave')
    """)
    with (
        pytest.raises(IntegrityError, match="one_active_visit_per_customer_per_day"),
        postgres.transaction() as connection,
    ):
        connection.execute(insert, {"day": seed.tomorrow()})

    # A cancelled visit is history, so a new one is allowed.
    with postgres.transaction() as connection:
        connection.execute(
            text("UPDATE visits SET status = :status WHERE customer_id = 'C101'"),
            {"status": VisitStatus.CANCELLED.value},
        )
        connection.execute(insert, {"day": seed.tomorrow()})


def test_same_call_turn_cannot_be_saved_twice(fresh_db: None) -> None:
    insert = text("""
        INSERT INTO call_responses (call_id, turn, customer_id, visit_id, input_type, input_value)
        VALUES ('call-1', 1, 'C101', 1, 'dtmf', '1')
    """)
    with postgres.transaction() as connection:
        connection.execute(insert)
    with pytest.raises(IntegrityError, match="call_id"), postgres.transaction() as connection:
        connection.execute(insert)
    assert count("call_responses") == 1


# --- Outbox and MongoDB ---


def test_outbox_delivers_and_later_changes_update_the_same_document(fresh_db: None) -> None:
    case = make_case("call-2", Priority.URGENT)
    queue_case(case)
    assert outbox.deliver_pending() == (1, 0, None)
    assert outbox.deliver_pending() == (0, 0, None)

    with postgres.transaction() as connection:
        outbox.save_document(connection, CASES, "call-2", {"status": HandoffStatus.ASSIGNED})
    assert outbox.deliver_pending().delivered == 1

    [saved] = mongo.find_human_cases()
    assert saved["status"] == "assigned"
    assert saved["reason"] == case.reason
    # MongoDB keeps milliseconds, not microseconds.
    assert abs(saved["created_at"] - case.created_at) < timedelta(milliseconds=1)


def test_outbox_recovers_after_mongodb_failure(
    fresh_db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    queue_case(make_case("call-3"))
    queue_case(make_case("call-4"))

    def fail(*_: object) -> None:
        raise ServerSelectionTimeoutError("secret-host.example.net")

    with monkeypatch.context() as patch:
        patch.setattr(mongo, "upsert_document", fail)
        result = outbox.deliver_pending()
    assert (result.delivered, result.failed) == (0, 1)  # It stops at the first failure.
    assert "secret-host" not in str(result.error)

    waiting = outbox.list_undelivered(CASES)
    assert [row["call_id"] for row in waiting] == ["call-3", "call-4"]
    assert waiting[0]["attempts"] == 1
    assert waiting[0]["document"]["reason"] == "Customer reported a burning smell."
    assert mongo.find_human_cases() == []

    assert outbox.deliver_pending().delivered == 2
    assert outbox.list_undelivered() == []
    assert len(mongo.find_human_cases()) == 2


def test_outbox_rolls_back_with_the_callers_transaction(fresh_db: None) -> None:
    with pytest.raises(RuntimeError), postgres.transaction() as connection:
        outbox.save_document(connection, CASES, "call-5", make_case("call-5").model_dump())
        raise RuntimeError("booking failed")
    assert count("mongo_outbox") == 0


def test_human_cases_are_urgent_first(fresh_db: None) -> None:
    queue_case(make_case("call-normal"))
    queue_case(make_case("call-urgent", Priority.URGENT))
    outbox.deliver_pending()
    assert [case["call_id"] for case in mongo.find_human_cases()] == ["call-urgent", "call-normal"]
    assert mongo.find_human_cases(HandoffStatus.RESOLVED) == []


def test_decision_log_holds_node_entries(fresh_db: None) -> None:
    entry = {"node": "calling_agent", "output": "नमस्ते", "at": datetime.now(UTC)}
    with postgres.transaction() as connection:
        outbox.save_document(
            connection,
            MongoCollection.AGENT_DECISION_LOGS,
            "call-6",
            {"customer_id": "C105", "decision": "scheduled", "execution_logs": [entry]},
        )
    outbox.deliver_pending()
    saved = mongo.get_document(MongoCollection.AGENT_DECISION_LOGS, "call-6")
    assert saved is not None
    assert saved["execution_logs"][0]["node"] == "calling_agent"
    assert saved["execution_logs"][0]["output"] == "नमस्ते"


# --- Schedule query ---


def test_tomorrow_schedule_query(fresh_db: None) -> None:
    query = (PROJECT_ROOT / "sql" / "tomorrow_schedule.sql").read_text(encoding="utf-8")
    with postgres.transaction() as connection:
        rows = connection.exec_driver_sql(query).mappings().all()
    assert len(rows) == 10
    order = [(row["technician_id"], row["slot"]) for row in rows]
    assert order == sorted(order)
    assert rows[0]["customer"] == "Aarav Mehta"
    assert get_settings().postgres_database == "shramii_test"
