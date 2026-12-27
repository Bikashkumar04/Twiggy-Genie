import asyncio
from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.routing import Route
from mcp.types import ListToolsResult

from backend.app.api.cart import router as cart_router
from backend.app.api.catalogue import router as catalogue_router
from backend.app.api.genie import router as genie_router
from backend.app.api.identity import router as identity_router
from backend.app.api.orders import router as orders_router
from backend.app.auth import dummy_password_hash
from backend.app.commerce.errors import CommerceError
from backend.app.config import AuthSettings, GenieSettings, Settings
from backend.app.db import create_database_engine
from backend.app.mcp.server import create_mcp_server
from backend.app.mcp.transport import MCPTransport
from backend.app.simulator.worker import advance_batch

logger = logging.getLogger(__name__)


async def simulate_orders(engine: Engine, stop: asyncio.Event) -> None:
    while not stop.is_set():
        interval = 1
        try:
            await asyncio.to_thread(advance_batch, engine)
        except SQLAlchemyError as error:
            logger.warning("Order simulator will retry (%s)", type(error).__name__)
            interval = 5
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.auth_settings = AuthSettings()
    app.state.genie_settings = GenieSettings()
    dummy_password_hash()
    settings = Settings()
    engine = create_database_engine(settings)
    app.state.database = engine
    try:
        mcp_server = create_mcp_server(settings)
        app.state.genie_tools = ListToolsResult(tools=await mcp_server.list_tools())
        app.state.mcp_http_app = mcp_server.streamable_http_app()
        async with mcp_server.session_manager.run():
            stop = asyncio.Event()
            simulator = asyncio.create_task(simulate_orders(engine, stop)) if settings.order_simulator_in_api else None
            try:
                yield
            finally:
                stop.set()
                if simulator is not None:
                    await simulator
    finally:
        engine.dispose()


app = FastAPI(title="Twiggy Commerce API", lifespan=lifespan)
app.include_router(identity_router)
app.include_router(catalogue_router)
app.include_router(cart_router)
app.include_router(orders_router)
app.include_router(genie_router)
app.router.routes.append(Route("/mcp", endpoint=MCPTransport()))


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


static_dir = GenieSettings().genie_static_dir
if static_dir is not None:
    app.mount("/", StaticFiles(directory=static_dir, html=True), name="genie-web")
