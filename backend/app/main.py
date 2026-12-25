from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.config import Settings
from backend.app.db import create_database_engine

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    engine = create_database_engine(Settings())
    app.state.database = engine
    try:
        yield
    finally:
        engine.dispose()


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)


@app.get("/health")
def health(request: Request) -> dict[str, str]:
    try:
        with request.app.state.database.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        logger.warning("Database health check failed (%s)", type(error).__name__)
        raise HTTPException(status_code=503, detail="Database unavailable") from error

    return {"status": "ok"}
