"""Apply migrations and ensure the bundled catalogue is present before serving traffic."""

from time import sleep

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.app.config import Settings
from backend.app.db import create_database_engine
from backend.app.models import Dish, Restaurant
from scripts.import_catalogue import DEFAULT_DATASET, load_catalogue, upsert_rows

CATALOGUE_COUNTS = (120, 3000)
STARTUP_LOCK = 0x545749474759


def main() -> None:
    restaurants, dishes = load_catalogue(DEFAULT_DATASET)
    if (len(restaurants), len(dishes)) != CATALOGUE_COUNTS:
        raise SystemExit("Expected 120 restaurants and 3000 dishes in the bundled catalogue.")

    engine = create_database_engine(Settings())
    try:
        for delay in (1, 2, 4, None):
            try:
                with engine.begin() as connection:
                    # Serialize startup initialization across overlapping container deploys.
                    connection.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": STARTUP_LOCK})
                    config = Config("alembic.ini")
                    config.attributes["connection"] = connection
                    command.upgrade(config, "head")
                    upsert_rows(connection, Restaurant.__table__, restaurants, preserve_existing=True)
                    upsert_rows(connection, Dish.__table__, dishes, preserve_existing=True)
                break
            except OperationalError:
                if delay is None:
                    raise SystemExit("Could not initialize PostgreSQL. Check DATABASE_URL and database availability.") from None
                print("PostgreSQL is temporarily unavailable. Retrying startup initialization.", flush=True)
                sleep(delay)
    finally:
        engine.dispose()
    print(f"Catalogue ready with {len(restaurants)} restaurants and {len(dishes)} dishes.")


if __name__ == "__main__":
    main()
