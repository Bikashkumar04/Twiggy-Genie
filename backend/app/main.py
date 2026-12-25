from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.api.cart import router as cart_router
from backend.app.api.catalogue import router as catalogue_router
from backend.app.api.identity import router as identity_router
from backend.app.api.orders import router as orders_router
from backend.app.auth import dummy_password_hash
from backend.app.commerce.errors import CommerceError
from backend.app.config import AuthSettings, Settings
from backend.app.db import create_database_engine

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.auth_settings = AuthSettings()
    dummy_password_hash()
    engine = create_database_engine(Settings())
    app.state.database = engine
    try:
        yield
    finally:
        engine.dispose()


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)
app.include_router(identity_router)
app.include_router(catalogue_router)
app.include_router(cart_router)
app.include_router(orders_router)


@app.exception_handler(CommerceError)
async def commerce_error(request: Request, error: CommerceError) -> JSONResponse:
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": {"code": error.code, "message": str(error)}},
    )


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
    details = [
        {"loc": issue["loc"], "msg": issue["msg"], "type": issue["type"]}
        for issue in error.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": details})


@app.get("/health")
def health(request: Request) -> dict[str, str]:
    try:
        with request.app.state.database.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        logger.warning("Database health check failed (%s)", type(error).__name__)
        raise HTTPException(status_code=503, detail="Database unavailable") from error

    return {"status": "ok"}
