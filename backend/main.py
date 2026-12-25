from contextlib import asynccontextmanager
import logging
import httpx
import os
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from sqlalchemy import text

from backend.config import get_settings
from backend.store import Session, database_url, engine, initialize
from cryptography.fernet import Fernet
from backend.eval_api import router as eval_router
from backend.ops import router as ops_router
from backend import ops
from backend import reminders, recovery

settings = get_settings()
logging.getLogger("httpx").setLevel(logging.WARNING)


def validate_hosted_configuration(config):
    if not config.require_postgres:
        return
    if not database_url(config.database_url).startswith("postgresql+psycopg://"):
        raise RuntimeError("A PostgreSQL DATABASE_URL is required for hosted mode")
    if not config.ops_password or not config.demo_tms_key:
        raise RuntimeError("Hosted mode requires Ops credentials and a disposable demo TMS key")
    try:
        Fernet(config.encryption_key.encode())
    except (ValueError, TypeError):
        raise RuntimeError("Hosted mode requires a valid Fernet ENCRYPTION_KEY") from None


@asynccontextmanager
async def lifespan(app):
    validate_hosted_configuration(settings)
    initialize()
    from backend.memory import prune, start_cleanup, stop_cleanup
    with Session.begin() as session:
        prune(session)
    start_cleanup()
    reminders.resume()
    recovery.resume()
    ops.start_services()
    try:
        yield
    finally:
        await reminders.stop()
        await recovery.stop()
        await ops.stop_services()
        await stop_cleanup()
        engine.dispose()


app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)
app.include_router(eval_router)
app.include_router(ops_router)
app.mount("/ui", StaticFiles(directory=Path(__file__).resolve().parent.parent / "frontend", html=True), name="ui")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.exception_handler(httpx.HTTPError)
async def upstream_error(request: Request, error: httpx.HTTPError):
    return JSONResponse(status_code=502, content={"detail": "Upstream service unavailable"})


@app.get("/health/live")
def live():
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse(url="/ui/")


@app.get("/health/ready")
def ready():
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    revision = os.getenv("RENDER_GIT_COMMIT") or os.getenv("APP_REVISION", "")
    return {"status": "ready", "revision": revision if re.fullmatch(r"[0-9a-fA-F]{7,40}", revision) else None}
