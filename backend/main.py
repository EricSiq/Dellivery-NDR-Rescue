from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from sqlalchemy import text

from backend.config import get_settings
from backend.store import engine, initialize
from backend.eval_api import router as eval_router
from backend.ops import router as ops_router

settings = get_settings()
@asynccontextmanager
async def lifespan(app):
    initialize()
    yield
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


@app.get("/health/live")
def live():
    return {"status": "ok"}


@app.get("/health/ready")
def ready():
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    return {"status": "ready"}
