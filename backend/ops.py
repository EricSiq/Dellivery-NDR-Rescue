import secrets
from datetime import datetime, timedelta, timezone
import asyncio
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import select
from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.store import BrandConfig, Conversation, Outbox, Session
from backend import eval_api
from backend.tms import TMSClient
from backend.recovery import recover_pending
from backend.diagnostics import trace_context
from backend.agent import safe_reply, private_prompt
from backend.policy import ALL_ACTIONS, PILOT_BRANDS, get_policy

router = APIRouter(prefix="/api/ops")
security = HTTPBasic()
sync_task: asyncio.Task | None = None
sync_status = {"state": "idle", "processed": 0}


def demo_tenant():
    key = get_settings().demo_tms_key
    if not key:
        raise HTTPException(503, "Configure a disposable demo TMS key")
    return eval_api.tenant_id(key)


def authorize(credentials: HTTPBasicCredentials = Depends(security)):
    settings = get_settings()
    if not settings.ops_password or not (
        secrets.compare_digest(credentials.username.encode(), settings.ops_username.encode())
        and secrets.compare_digest(credentials.password.encode(), settings.ops_password.encode())
    ):
        raise HTTPException(401, "Invalid demo login", headers={"WWW-Authenticate": "Basic"})


class BrandPolicyUpdate(BaseModel):
    tone: Literal["neutral", "formal", "friendly"]
    allowed_actions: list[Literal["reattempt", "address_update", "prepaid", "rto"]]


@router.get("/brands", dependencies=[Depends(authorize)])
def brands():
    tenant = demo_tenant()
    with Session() as session:
        names = set(PILOT_BRANDS) | set(session.scalars(select(Conversation.brand).where(
            Conversation.tenant_id == tenant, Conversation.brand != "")))
        return [get_policy(session, tenant, name) for name in sorted(names)]


@router.put("/brands/{brand}", dependencies=[Depends(authorize)])
def update_brand(brand: str, body: BrandPolicyUpdate):
    tenant = demo_tenant()
    if not 1 <= len(brand) <= 100:
        raise HTTPException(422, "Invalid brand")
    with Session.begin() as session:
        row = session.get(BrandConfig, (tenant, brand))
        if not row:
            row = BrandConfig(tenant_id=tenant, brand=brand)
            session.add(row)
        row.tone = body.tone
        row.allowed_actions = [action for action in ALL_ACTIONS if action in body.allowed_actions]
    return {"brand": brand, "tone": body.tone, "allowed_actions": row.allowed_actions}


@router.get("/conversations", dependencies=[Depends(authorize)])
def conversations(state: str | None = None):
    with Session() as session:
        query = select(Conversation).where(Conversation.tenant_id == demo_tenant())
        if state:
            query = query.where(Conversation.state == state)
        return [{"id": row.id, "awb": row.awb, "state": row.state, "suppressed": row.suppressed,
                 "brand": row.brand, "suspected_fake_attempt": row.suspected_fake_attempt,
                 "events": row.events} for row in session.scalars(query.limit(200))]


@router.get("/outbox", dependencies=[Depends(authorize)])
def outbox():
    with Session() as session:
        query = select(Outbox).join(Conversation, Outbox.conversation_id == Conversation.id).where(
            Conversation.tenant_id == demo_tenant())
        return [{"operation": row.key[:12], "conversation_id": row.conversation_id,
                 "action": row.action, "status": row.status}
                for row in session.scalars(query.limit(200))]


@router.post("/conversations/{identifier}/takeover", dependencies=[Depends(authorize)])
async def takeover(identifier: str):
    async with eval_api.conversation_locks[identifier]:
        return take_over_locked(identifier)


def take_over_locked(identifier: str):
    with Session.begin() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != demo_tenant():
            raise HTTPException(404, "Conversation not found")
        if row.suppressed:
            raise HTTPException(409, "Conversation opted out")
        row.state = "HUMAN_TAKEOVER"
        row.pending = None
        row.events = [*row.events, {"type": "human_takeover"}]
        return {"state": row.state}


class OperatorMessage(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@router.post("/conversations/{identifier}/reply", dependencies=[Depends(authorize)])
async def operator_reply(identifier: str, body: OperatorMessage):
    async with eval_api.conversation_locks[identifier]:
        with Session.begin() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != demo_tenant():
                raise HTTPException(404, "Conversation not found")
            if row.suppressed or row.state != "HUMAN_TAKEOVER":
                raise HTTPException(409, "Human takeover required")
            if not safe_reply(body.text):
                raise HTTPException(422, "Unsupported promise")
            masked, _ = private_prompt(body.text)
            row.events = [*row.events, {"type": "operator_reply", "reply": masked,
                                        "sealed": eval_api.seal({"text": body.text}),
                                        "at": datetime.now(timezone.utc).isoformat()}]
    return {"messages": [{"text": body.text}]}


@router.post("/conversations/{identifier}/handback", dependencies=[Depends(authorize)])
async def handback(identifier: str):
    async with eval_api.conversation_locks[identifier]:
        with Session.begin() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != demo_tenant():
                raise HTTPException(404, "Conversation not found")
            if row.suppressed or row.state != "HUMAN_TAKEOVER":
                raise HTTPException(409, "Conversation cannot be handed back")
            row.state = "COLLECTING_DETAILS"
            row.events = [*row.events, {"type": "handback", "at": datetime.now(timezone.utc).isoformat()}]
    return {"state": "COLLECTING_DETAILS"}


@router.get("/simulator/{identifier}/operator-messages", dependencies=[Depends(authorize)])
def operator_messages(identifier: str):
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != demo_tenant():
            raise HTTPException(404, "Conversation not found")
        if row.suppressed:
            return {"messages": []}
        return {"messages": [eval_api.unseal(event["sealed"]) for event in row.events
                             if event.get("type") == "operator_reply"]}


@router.get("/metrics", dependencies=[Depends(authorize)])
def metrics():
    with Session() as session:
        tenant = demo_tenant()
        rows = list(session.scalars(select(Conversation).where(Conversation.tenant_id == tenant)))
        operations = select(Outbox).join(Conversation, Outbox.conversation_id == Conversation.id).where(
            Conversation.tenant_id == tenant)
        return {"contacted": len(rows), "resolved": sum(row.state == "RESOLVED" for row in rows),
                "opted_out": sum(row.suppressed for row in rows),
                "scheduled": sum(1 for row in session.scalars(operations) if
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
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != demo_tenant():
            raise HTTPException(404, "Conversation not found")
    diagnostics = {}
    token = trace_context.set(diagnostics)
    try:
        response = await eval_api.message(identifier, body)
    finally:
        trace_context.reset(token)
    with Session() as session:
        query = select(Outbox).where(Outbox.conversation_id == identifier)
        diagnostics["outbox"] = [{"operation": row.key[:12], "action": row.action,
                                  "status": row.status, "attempts": row.attempts}
                                 for row in session.scalars(query)]
    return {**response, "inspector": diagnostics}


async def sync_ndrs():
    settings = get_settings()
    client = TMSClient(settings.tms_base_url, settings.demo_tms_key, eval_api.limiter)
    client.max_rate_wait = None
    try:
        credential = eval_api.cipher().encrypt(settings.demo_tms_key.encode()).decode()
        async for page in client.ndr_pages():
            with Session.begin() as session:
                for row in page:
                    existing = session.scalars(select(Conversation).where(
                        Conversation.ndr_id == row["ndr_id"], Conversation.awb == row["awb"],
                        Conversation.tenant_id == demo_tenant()
                    )).first()
                    if not existing:
                        session.add(Conversation(id=str(uuid.uuid4()), awb=row["awb"], ndr_id=row["ndr_id"],
                                                 credential=credential, tenant_id=demo_tenant(), brand=row.get("brand", ""),
                                                 state="QUEUED",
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


@router.post("/recover", dependencies=[Depends(authorize)])
async def recover():
    return await recover_pending(demo_tenant())


@router.post("/check-reminders", dependencies=[Depends(authorize)])
def check_reminders():
    from backend.reminders import advance
    return advance(tenant=demo_tenant())
