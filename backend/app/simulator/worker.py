import argparse
import logging
from datetime import datetime, timezone
from time import sleep

from sqlalchemy import Engine, select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from backend.app.commerce.orders import TRANSITIONS, advance_order
from backend.app.config import Settings
from backend.app.db import create_database_engine
from backend.app.models import Order

logger = logging.getLogger(__name__)

def advance_due_orders(session: Session, now: datetime, limit: int = 100) -> int:
    statement = (
        select(Order)
        .where(Order.next_transition_at <= now, Order.status.in_(TRANSITIONS))
        .order_by(Order.next_transition_at, Order.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    orders = list(session.scalars(statement))
    for order in orders:
        advance_order(session, order, now)
    return len(orders)


def advance_batch(engine: Engine) -> int:
    with Session(engine) as session, session.begin():
        return advance_due_orders(session, datetime.now(timezone.utc))


def main() -> None:
    parser = argparse.ArgumentParser(description="Advance simulated Twiggy order statuses.")
    parser.add_argument("--once", action="store_true", help="Process one batch and exit")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    engine = create_database_engine(Settings())
    try:
        while True:
            try:
                count = advance_batch(engine)
            except (OperationalError, ProgrammingError) as error:
                if isinstance(error, ProgrammingError):
                    if getattr(error.orig, "sqlstate", None) != "42P01":
                        raise
                    message = "The order schema is not ready. Apply database migrations."
                else:
                    message = "Could not reach PostgreSQL. Check that the database is running."
                if args.once:
                    parser.exit(1, message + "\n")
                logger.warning("%s Retrying in five seconds.", message)
                sleep(5)
                continue

            if count or args.once:
                logger.info("Advanced %s order(s)", count)
            if args.once:
                return
            if not count:
                sleep(1)
    except KeyboardInterrupt:
        return
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
