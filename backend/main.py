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
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)


class SecurityHeadersMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = message.setdefault("headers", [])
                existing = {k.lower() for k, _ in headers}
                def add(name, value):
                    key = name.encode("latin-1")
                    if key.lower() not in existing:
                        headers.append((key, value.encode("latin-1")))
                add("X-Content-Type-Options", "nosniff")
                add("X-Frame-Options", "DENY")
                add("Referrer-Policy", "no-referrer")
                add("Permissions-Policy", "camera=(), geolocation=(), microphone=(self)")
                if path.startswith("/ui"):
                    add("Cache-Control", "no-cache")
                    add("Content-Security-Policy",
                        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                        "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
                elif path.startswith("/api/ops"):
                    add("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)


app.add_middleware(SecurityHeadersMiddleware)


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
