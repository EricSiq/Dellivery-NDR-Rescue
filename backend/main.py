from contextlib import asynccontextmanager
import httpx
import os
import re
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from urllib.parse import urlsplit
from sqlalchemy import text

from backend.auth import validate_auth_configuration
from backend.config import get_settings
from backend.crypto import validate_encryption_keys
from backend.logging_config import configure_logging, correlation_id_var
from backend.store import Session, database_url, engine, initialize
from backend.eval_api import router as eval_router
from backend.messaging import router as webhook_router
from backend.whatsapp import router as whatsapp_router
from backend.ops import router as ops_router
from backend import ops
from backend import reminders, recovery

settings = get_settings()
configure_logging(settings.log_format)
_CORR_ID_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")


def validate_hosted_configuration(config):
    if config.outbound_messaging_enabled:
        if config.channel_provider == "whatsapp":
            from backend.whatsapp import validate_whatsapp
            validate_whatsapp(config)
            if config.pilot_tenant_allowlist.strip() != config.whatsapp_tenant_id:
                raise RuntimeError("WhatsApp requires a single matching pilot tenant")
            native = bool(config.whatsapp_app_secret and config.whatsapp_verify_token)
            gateway = bool(config.messaging_webhook_secret)
            if not config.messaging_webhooks_enabled or not (native or gateway):
                raise RuntimeError("WhatsApp requires native webhook secrets or a signed gateway")
        elif config.channel_provider != "local_fake" or config.auth_mode.strip().lower() == "production":
            raise RuntimeError("Production outbound requires a live channel adapter")
    validate_auth_configuration(config)
    from backend.voice import validate_voice_configuration
    validate_voice_configuration(config)
    native_webhook = (config.channel_provider == "whatsapp" and config.whatsapp_phone_id
                      and config.whatsapp_app_secret and config.whatsapp_verify_token)
    if (config.messaging_webhooks_enabled and not native_webhook
            and not (config.messaging_webhook_secret or "").strip()):
        raise RuntimeError("MESSAGING_WEBHOOK_SECRET is required when MESSAGING_WEBHOOKS_ENABLED=true")
    if not config.require_postgres:
        return
    if not database_url(config.database_url).startswith("postgresql+psycopg://"):
        raise RuntimeError("A PostgreSQL DATABASE_URL is required for hosted mode")
    if (config.auth_mode or "demo").strip().lower() == "demo" and (not config.ops_password or not config.demo_tms_key):
        raise RuntimeError("Hosted mode requires Ops credentials and a disposable demo TMS key")
    validate_encryption_keys(config)


@asynccontextmanager
async def lifespan(app):
    if settings.process_role not in {"combined", "web", "worker"}:
        raise RuntimeError("PROCESS_ROLE must be combined, web or worker")
    if settings.process_role != "combined" and settings.coordinator_mode != "database":
        raise RuntimeError("Split roles require COORDINATOR_MODE=database")
    if settings.process_role != "combined" and not settings.require_postgres:
        raise RuntimeError("Split roles require REQUIRE_POSTGRES=true")
    validate_hosted_configuration(settings)
    initialize()
    if settings.process_role == "web":
        try:
            yield
        finally:
            engine.dispose()
        return
    from backend.memory import prune, start_cleanup, stop_cleanup
    with Session.begin() as session:
        prune(session)
    start_cleanup()
    reminders.resume()
    recovery.resume()
    ops.start_services()
    from backend.messaging import start_outbound_worker, stop_outbound_worker
    from backend.retention import start_retention_scheduler, stop_retention_scheduler
    from backend.voice import start_voice_worker, stop_voice_worker
    start_outbound_worker()
    start_voice_worker()
    start_retention_scheduler()
    from backend.worker import start_sweep, stop_sweep
    if settings.process_role == "worker":
        start_sweep()
    try:
        yield
    finally:
        await stop_sweep()
        await stop_retention_scheduler()
        await stop_voice_worker()
        await stop_outbound_worker()
        await reminders.stop()
        await recovery.stop()
        await ops.stop_services()
        await stop_cleanup()
        engine.dispose()


app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)
app.include_router(eval_router)
app.include_router(ops_router)
app.include_router(webhook_router)
app.include_router(whatsapp_router)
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
                corr = correlation_id_var.get()
                if corr:
                    add("X-Correlation-ID", corr)
                if path.startswith("/ui"):
                    add("Cache-Control", "no-cache")
                    add("Content-Security-Policy",
                        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                        "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
                elif path.startswith("/api/ops"):
                    add("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)


class CorrelationIdMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        raw = headers.get(b"x-correlation-id", b"").decode("ascii", "ignore").strip()
        corr = raw if _CORR_ID_RE.fullmatch(raw) else uuid.uuid4().hex
        token = correlation_id_var.set(corr)
        try:
            await self.app(scope, receive, send)
        finally:
            correlation_id_var.reset(token)


class RequestBoundaryMiddleware:
    """Bound API bodies and reject cross-origin browser mutations to Ops."""

    MAX_BODY = 65536

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        method = scope.get("method", "")
        if (scope["type"] != "http" or method not in {"POST", "PUT", "PATCH", "DELETE"}
                or not path.startswith(("/api/ops/", "/api/eval/", "/api/webhooks/"))):
            return await self.app(scope, receive, send)
        headers = {k.lower(): v for k, v in scope["headers"]}
        if path.startswith("/api/ops/"):
            origin = headers.get(b"origin")
            site = headers.get(b"sec-fetch-site", b"").lower()
            try:
                parsed = urlsplit(origin.decode("ascii")) if origin else None
                same_origin = (parsed is None or (
                    parsed.scheme in {"http", "https"} and
                    parsed.netloc.casefold() == headers.get(b"host", b"").decode("ascii").casefold()
                    and not parsed.path and not parsed.query and not parsed.fragment))
            except (UnicodeError, ValueError):
                same_origin = False
            if site == b"cross-site" or not same_origin:
                return await JSONResponse({"detail": "Cross-origin mutation rejected"}, status_code=403)(scope, receive, send)
        length = headers.get(b"content-length")
        if length is not None:
            try:
                size = int(length)
                if size < 0:
                    raise ValueError
            except ValueError:
                return await JSONResponse({"detail": "Invalid content length"}, status_code=400)(scope, receive, send)
            if size > self.MAX_BODY:
                return await JSONResponse({"detail": "Request body too large"}, status_code=413)(scope, receive, send)
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.MAX_BODY:
                return await JSONResponse({"detail": "Request body too large"}, status_code=413)(scope, receive, send)
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


app.add_middleware(RequestBoundaryMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(CorrelationIdMiddleware)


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
