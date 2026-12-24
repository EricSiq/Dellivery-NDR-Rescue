from contextlib import asynccontextmanager
import logging
import httpx

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from sqlalchemy import text

from backend.config import get_settings
from backend.store import engine, initialize
from backend.eval_api import router as eval_router
from backend.ops import router as ops_router
from backend import ops
from backend import reminders, recovery

settings = get_settings()
logging.getLogger("httpx").setLevel(logging.WARNING)
@asynccontextmanager
async def lifespan(app):
    initialize()
    reminders.resume()
    recovery.resume()
    ops.start_services()
    try:
        yield
    finally:
        await reminders.stop()
        await recovery.stop()
        await ops.stop_services()
        engine.dispose()


app = FastAPI(title="Dellivery NDR Rescue", lifespan=lifespan)
app.include_router(eval_router)
app.include_router(ops_router)
app.mount("/ui", StaticFiles(directory=Path(__file__).resolve().parent.parent / "frontend", html=True), name="ui")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.exception_handler(httpx.HTTPError)
async def upstream_error(request: Request, error: httpx.HTTPError):
    return JSONResponse(status_code=502, content={"detail": "Upstream service unavailable"})


@app.get("/health/live")
def live():
    return {"status": "ok"}


@app.get("/health/ready")
def ready():
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    return {"status": "ready"}
