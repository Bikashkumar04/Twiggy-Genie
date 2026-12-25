import argparse
import logging
from datetime import datetime, timedelta, timezone
from time import sleep

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from backend.app.commerce.orders import OrderStatus, record_status
from backend.app.config import Settings
from backend.app.db import create_database_engine
from backend.app.models import Order

logger = logging.getLogger(__name__)

# Each delay is the time the order spends in the status it is about to enter.
TRANSITIONS = {
    OrderStatus.PLACED: (OrderStatus.ACCEPTED, timedelta(seconds=8)),
    OrderStatus.ACCEPTED: (OrderStatus.PREPARING, timedelta(seconds=20)),
    OrderStatus.PREPARING: (OrderStatus.OUT_FOR_DELIVERY, timedelta(seconds=15)),
    OrderStatus.OUT_FOR_DELIVERY: (OrderStatus.DELIVERED, None),
}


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
        deadline = order.next_transition_at
        assert deadline is not None
        status, delay = TRANSITIONS[OrderStatus(order.status)]
        next_deadline = deadline + delay if delay is not None else None
        record_status(session, order, status, deadline, next_deadline)
    return len(orders)


def main() -> None:
    parser = argparse.ArgumentParser(description="Advance simulated Twiggy order statuses.")
    parser.add_argument("--once", action="store_true", help="Process one batch and exit")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    engine = create_database_engine(Settings())
    try:
        while True:
            try:
                with Session(engine) as session, session.begin():
                    count = advance_due_orders(session, datetime.now(timezone.utc))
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
