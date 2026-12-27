"""Prepare both databases.

python -m scripts.init_db           create what is missing and add demo data if empty
python -m scripts.init_db --reset   clear this project's data and add the demo data again
python -m scripts.init_db --test    do the same in the shramii_test databases
"""

import argparse
import sys

from app.config import AppEnv, ConfigError
from app.db import mongo, postgres, seed
from app.db.common import DatabaseUnavailableError


def initialise(app_env: AppEnv, reset: bool = False) -> None:
    """Create the databases, tables and indexes, then seed or reset the demo data."""
    created = postgres.create_database_if_missing(app_env)
    print("PostgreSQL database:", "created" if created else "already exists")
    postgres.apply_schema(app_env)
    print("PostgreSQL tables: ready")

    if reset:
        mongo.ensure_indexes(app_env)
        seed.reset_demo_data(app_env)
        print("MongoDB collections: ready\nDemo data: reset")
        return

    # Seed before MongoDB, so PostgreSQL is usable even if MongoDB is down.
    seeded = seed.seed_if_empty(app_env)
    print("Demo data:", "added" if seeded else "already there, left unchanged")
    mongo.ensure_indexes(app_env)
    print("MongoDB collections: ready")


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare the Shramii databases.")
    parser.add_argument("--reset", action="store_true", help="clear and re-add the demo data")
    parser.add_argument("--test", action="store_true", help="use the shramii_test databases")
    arguments = parser.parse_args()
    try:
        initialise("test" if arguments.test else "main", arguments.reset)
    except (ConfigError, DatabaseUnavailableError) as error:
        print(f"Setup stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
