import secrets
from datetime import datetime, timedelta, timezone
import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import select
from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.store import Conversation, Outbox, Session
from backend import eval_api
from backend.tms import TMSClient

router = APIRouter(prefix="/api/ops")
security = HTTPBasic()
sync_task: asyncio.Task | None = None
sync_status = {"state": "idle", "processed": 0}


def authorize(credentials: HTTPBasicCredentials = Depends(security)):
    settings = get_settings()
    if not settings.ops_password or not (
        secrets.compare_digest(credentials.username.encode(), settings.ops_username.encode())
        and secrets.compare_digest(credentials.password.encode(), settings.ops_password.encode())
    ):
        raise HTTPException(401, "Invalid demo login", headers={"WWW-Authenticate": "Basic"})


@router.get("/conversations", dependencies=[Depends(authorize)])
def conversations(state: str | None = None):
    with Session() as session:
        query = select(Conversation)
        if state:
            query = query.where(Conversation.state == state)
        return [{"id": row.id, "awb": row.awb, "state": row.state, "suppressed": row.suppressed,
                 "brand": row.brand, "suspected_fake_attempt": row.suspected_fake_attempt,
                 "events": row.events} for row in session.scalars(query.limit(200))]


@router.get("/outbox", dependencies=[Depends(authorize)])
def outbox():
    with Session() as session:
        return [{"operation": row.key[:12], "conversation_id": row.conversation_id,
                 "action": row.action, "status": row.status}
                for row in session.scalars(select(Outbox).limit(200))]


@router.post("/conversations/{identifier}/takeover", dependencies=[Depends(authorize)])
def takeover(identifier: str):
    with Session.begin() as session:
        row = session.get(Conversation, identifier)
        if not row:
            raise HTTPException(404, "Conversation not found")
        if row.suppressed:
            raise HTTPException(409, "Conversation opted out")
        row.state = "HUMAN_TAKEOVER"
        row.pending = None
        row.events = [*row.events, {"type": "human_takeover"}]
        return {"state": row.state}


@router.get("/metrics", dependencies=[Depends(authorize)])
def metrics():
    with Session() as session:
        rows = list(session.scalars(select(Conversation)))
        return {"contacted": len(rows), "resolved": sum(row.state == "RESOLVED" for row in rows),
                "opted_out": sum(row.suppressed for row in rows),
                "scheduled": sum(1 for row in session.scalars(select(Outbox)) if
                                 row.action == "reattempt" and row.status.startswith("SUCCEEDED"))}


class DemoStart(BaseModel):
    awb: str = Field(pattern=r"^[A-Za-z0-9_-]+$", max_length=100)


@router.post("/simulator/start", dependencies=[Depends(authorize)])
async def simulator_start(body: DemoStart):
    settings = get_settings()
    if not settings.demo_tms_key:
        raise HTTPException(503, "Configure a disposable demo TMS key")
    return await eval_api.start(eval_api.StartRequest(awb=body.awb, tms_api_key=settings.demo_tms_key))


@router.post("/simulator/{identifier}/messages", dependencies=[Depends(authorize)])
async def simulator_message(identifier: str, body: eval_api.MessageRequest):
    return await eval_api.message(identifier, body)


async def sync_ndrs():
    settings = get_settings()
    client = TMSClient(settings.tms_base_url, settings.demo_tms_key, eval_api.limiter)
    try:
        credential = eval_api.cipher().encrypt(settings.demo_tms_key.encode()).decode()
        async for page in client.ndr_pages():
            with Session.begin() as session:
                for row in page:
                    existing = session.scalars(select(Conversation).where(
                        Conversation.ndr_id == row["ndr_id"], Conversation.awb == row["awb"]
                    )).first()
                    if not existing:
                        session.add(Conversation(id=str(uuid.uuid4()), awb=row["awb"], ndr_id=row["ndr_id"],
                                                 credential=credential, brand=row.get("brand", ""),
                                                 reason_code=row["reason_code"],
                                                 events=[{"type": "ndr_ingested"}]))
                    sync_status["processed"] += 1
        sync_status["state"] = "complete"
    except Exception:
        sync_status["state"] = "failed"
    finally:
        await client.close()


@router.post("/sync", dependencies=[Depends(authorize)])
async def start_sync():
    global sync_task
    if not get_settings().demo_tms_key:
        raise HTTPException(503, "Configure a disposable demo TMS key")
    if sync_task is None or sync_task.done():
        sync_status.update(state="running", processed=0)
        sync_task = asyncio.create_task(sync_ndrs())
    return dict(sync_status)


@router.get("/sync", dependencies=[Depends(authorize)])
def sync_progress():
    return dict(sync_status)


@router.post("/check-reminders", dependencies=[Depends(authorize)])
def check_reminders():
    """Advance eligible simulator conversations after the silence window."""
    now = datetime.now(timezone.utc)
    reminded = handed_off = 0
    with Session.begin() as session:
        rows = session.scalars(select(Conversation).where(Conversation.state == "AWAITING_CUSTOMER"))
        for row in rows:
            created = row.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            age = now - created
            if row.suppressed:
                continue
            if age >= timedelta(minutes=15) and not row.reminder_sent:
                row.reminder_sent = True
                row.events = [*row.events, {"type": "reminder", "text": "Would you like help with your delivery?"}]
                reminded += 1
            elif age >= timedelta(minutes=30) and row.reminder_sent:
                row.state = "HUMAN_TAKEOVER"
                row.events = [*row.events, {"type": "silence_handoff"}]
                handed_off += 1
    return {"reminded": reminded, "handed_off": handed_off}
