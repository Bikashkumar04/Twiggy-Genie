from sqlalchemy import Engine, create_engine

from backend.app.config import Settings


def create_database_engine(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url,
        connect_args={"connect_timeout": 3},
        pool_pre_ping=True,
    )
