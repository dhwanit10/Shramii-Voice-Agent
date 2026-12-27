"""Demo data: 10 visits, 3 technicians and 4 waiting customers. All people are fictional."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, text

from app.config import TIMEZONE, AppEnv, ConfigError, get_settings
from app.db import mongo
from app.db.postgres import transaction
from app.schemas import Slot

PROJECT_TABLES = (
    "mongo_outbox",
    "call_responses",
    "technician_schedule",
    "waiting_list",
    "visits",
    "technicians",
    "customers",
)
# Created later by LangGraph. checkpoint_migrations is kept because it only stores a version.
CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")

TECHNICIANS = [
    ("T1", "Ramesh Patel", "+91 00000 00001"),
    ("T2", "Imran Shaikh", "+91 00000 00002"),
    ("T3", "Sunita Yadav", "+91 00000 00003"),
]

# (customer_id, name, address, language, appliance)
CUSTOMERS = [
    ("C101", "Aarav Mehta", "12 Shanti Nagar, Navrangpura, Ahmedabad", "English", "refrigerator"),
    ("C102", "Priya Sharma", "8 Gokul Residency, Satellite, Ahmedabad", "Hindi", "washing machine"),
    ("C103", "Rohan Desai", "45 Tulsi Apartments, Maninagar, Ahmedabad", "English", "microwave"),
    ("C104", "Neha Verma", "3 Ashirwad Flats, Paldi, Ahmedabad", "English", "washing machine"),
    ("C105", "Suresh Kumar", "27 Laxmi Society, Naranpura, Ahmedabad", "Hindi", "air conditioner"),
    ("C106", "Fatima Khan", "19 Noor Manzil, Jamalpur, Ahmedabad", "Hindi", "television"),
    ("C107", "Vikram Joshi", "61 Sun City, Bopal, Ahmedabad", "English", "water purifier"),
    ("C108", "Anjali Nair", "14 Green Park, Vastrapur, Ahmedabad", "English", "refrigerator"),
    (
        "C109",
        "Karan Malhotra",
        "7 Riverside Homes, Ashram Road, Ahmedabad",
        "English",
        "dishwasher",
    ),
    ("C110", "Meena Iyer", "33 Sai Krupa Society, Chandkheda, Ahmedabad", "English", "geyser"),
    ("C111", "Deepak Chauhan", "5 Om Residency, Ghatlodia, Ahmedabad", "Hindi", "refrigerator"),
    ("C112", "Kavita Rao", "22 Silver Heights, Thaltej, Ahmedabad", "English", "washing machine"),
    ("C113", "Manoj Gupta", "16 Shivam Flats, Bapunagar, Ahmedabad", "Hindi", "microwave"),
    ("C114", "Pooja Trivedi", "40 Anand Vihar, Gota, Ahmedabad", "English", "air conditioner"),
]

# Customers per slot, in technician order T1, T2, T3. None is a free place.
SEATS: dict[Slot, tuple[str | None, str | None, str | None]] = {
    Slot.SLOT_09: ("C101", "C102", "C103"),
    Slot.SLOT_11: ("C104", "C106", "C107"),
    Slot.SLOT_14: ("C105", "C108", None),
    Slot.SLOT_16: ("C109", "C110", None),
}

# Longest-waiting customer first.
WAITING = [
    ("C111", Slot.SLOT_09),
    ("C112", Slot.SLOT_11),
    ("C113", Slot.SLOT_09),
    ("C114", Slot.SLOT_11),
]


def tomorrow() -> date:
    """Tomorrow's date in India, whatever the computer's own time zone is."""
    return datetime.now(ZoneInfo(TIMEZONE)).date() + timedelta(days=1)


def get_service_date(connection: Connection) -> date | None:
    """The date the stored visits are for. If it is not tomorrow(), the demo data is out of date."""
    return connection.scalar(text("SELECT max(service_date) FROM visits"))


def seed_if_empty(app_env: AppEnv | None = None) -> bool:
    """Add the demo data to an empty database. Returns True if it was added now."""
    with transaction(app_env) as connection:
        if connection.scalar(text("SELECT EXISTS (SELECT 1 FROM customers)")):
            return False
        _insert_demo_data(connection)
        return True


def reset_demo_data(app_env: AppEnv | None = None) -> None:
    """Clear this project's data in both databases and add the demo data again."""
    settings = get_settings(app_env)
    settings.check_database_names()
    # MongoDB first: if it is down, this stops before PostgreSQL is changed.
    mongo.clear_collections(app_env)
    with transaction(app_env) as connection:
        if connection.scalar(text("SELECT current_database()")) != settings.postgres_database:
            raise ConfigError("Connected to an unexpected PostgreSQL database. Nothing was reset.")
        _truncate_tables(connection)
        _insert_demo_data(connection)


def _truncate_tables(connection: Connection) -> None:
    # Fail quickly instead of freezing if another transaction is still using these tables.
    connection.execute(text("SET LOCAL lock_timeout = '5s'"))
    existing = connection.scalars(
        text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'shramii' AND tablename = ANY(:t)"
        ),
        {"t": [*PROJECT_TABLES, *CHECKPOINT_TABLES]},
    ).all()
    # The names come only from the fixed lists above, so building this text is safe.
    tables = ", ".join(f"shramii.{name}" for name in existing)
    connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY"))


def _insert_demo_data(connection: Connection) -> None:
    service_date = tomorrow()
    connection.execute(
        text(
            "INSERT INTO technicians (technician_id, full_name, phone) VALUES (:id, :name, :phone)"
        ),
        [{"id": id_, "name": name, "phone": phone} for id_, name, phone in TECHNICIANS],
    )
    connection.execute(
        text("""
            INSERT INTO customers (customer_id, full_name, phone, address, preferred_language)
            VALUES (:id, :name, :phone, :address, :language)
        """),
        [
            # C101 gets +91 00000 00101, which is clearly not a real number.
            {
                "id": id_,
                "name": name,
                "phone": f"+91 00000 00{id_[1:]}",
                "address": address,
                "language": language,
            }
            for id_, name, address, language, _ in CUSTOMERS
        ],
    )

    appliances = {customer[0]: customer[4] for customer in CUSTOMERS}
    booked = {
        customer_id: (technician[0], slot)
        for slot, seats in SEATS.items()
        for technician, customer_id in zip(TECHNICIANS, seats, strict=True)
        if customer_id
    }
    for customer_id, (technician_id, slot) in sorted(booked.items()):
        # Problem and landmark stay empty, because the Detail Agent collects them in the call.
        visit_id = connection.scalar(
            text("""
                INSERT INTO visits (customer_id, service_date, appliance)
                VALUES (:customer_id, :service_date, :appliance) RETURNING visit_id
            """),
            {
                "customer_id": customer_id,
                "service_date": service_date,
                "appliance": appliances[customer_id],
            },
        )
        connection.execute(
            text("""
                INSERT INTO technician_schedule (technician_id, visit_id, service_date, slot)
                VALUES (:technician_id, :visit_id, :service_date, :slot)
            """),
            {
                "technician_id": technician_id,
                "visit_id": visit_id,
                "service_date": service_date,
                "slot": slot.value,
            },
        )

    for position, (customer_id, slot) in enumerate(WAITING):
        connection.execute(
            text("""
                INSERT INTO waiting_list
                    (customer_id, service_date, appliance, preferred_slot, waiting_since)
                VALUES (:customer_id, :service_date, :appliance, :slot,
                        now() - make_interval(hours => :hours))
            """),
            {
                "customer_id": customer_id,
                "service_date": service_date,
                "appliance": appliances[customer_id],
                "slot": slot.value,
                "hours": len(WAITING) - position,
            },
        )
