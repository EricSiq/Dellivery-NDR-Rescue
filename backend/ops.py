import secrets
from datetime import datetime, timezone
import asyncio
import httpx
import uuid
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, Query
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import select, update
from pydantic import BaseModel, Field

from backend.config import get_settings
from backend.store import BrandConfig, Conversation, Outbox, Session, ShipmentObservation, SyncCheckpoint
from backend import eval_api, memory
from backend.explain import build_explanation
from backend.tms import TMSClient
from backend.recovery import recover_pending
from backend.diagnostics import trace_context
from backend.agent import safe_reply, private_prompt
from backend.policy import ALL_ACTIONS, ALL_LANGUAGES, PILOT_BRANDS, get_policy
from backend.metrics import calculate
from backend.tms import effect_landed
from backend.clock import source_timestamp

router = APIRouter(prefix="/api/ops")
logger = logging.getLogger(__name__)
security = HTTPBasic()
sync_task: asyncio.Task | None = None
sync_status = {"state": "idle", "processed": 0}
poller_task: asyncio.Task | None = None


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
        # A challenge on fetch can open the browser's native login dialog.
        raise HTTPException(403, "Invalid demo login")
    return credentials.username


class BrandPolicyUpdate(BaseModel):
    tone: Literal["neutral", "formal", "friendly"]
    allowed_actions: list[Literal["reattempt", "address_update", "prepaid", "rto"]]
    allowed_languages: list[Literal["en", "hinglish", "hi", "ta"]] = Field(
        default_factory=lambda: list(ALL_LANGUAGES), min_length=1)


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
        row.allowed_languages = [lang for lang in ALL_LANGUAGES if lang in body.allowed_languages]
    return {"brand": brand, "tone": body.tone, "allowed_actions": row.allowed_actions,
            "allowed_languages": row.allowed_languages}


@router.get("/conversations", dependencies=[Depends(authorize)])
def conversations(state: str | None = None, offset: int = Query(default=0, ge=0)):
    with Session() as session:
        query = select(Conversation).where(Conversation.tenant_id == demo_tenant())
        if state:
            query = query.where(Conversation.state == state)
        return [{"id": row.id, "awb": row.awb, "state": row.state, "suppressed": row.suppressed,
                 "brand": row.brand, "reason_code": row.reason_code,
                 "suspected_fake_attempt": row.suspected_fake_attempt,
                 "events": [{k: v for k, v in event.items() if k not in {"sealed", "transcript_sealed"}}
                            for event in row.events]}
                for row in session.scalars(query.order_by(Conversation.created_at.desc(), Conversation.id.desc()).offset(offset).limit(200))]


@router.get("/conversations/{identifier}/transcript")
async def transcript(identifier: str, response: Response, username: str = Depends(authorize)):
    response.headers["Cache-Control"] = "no-store"
    async with eval_api.conversation_locks[identifier]:
        return read_transcript(identifier, username)


@router.get("/conversations/{identifier}/explain", dependencies=[Depends(authorize)])
async def explain(identifier: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    async with eval_api.conversation_locks[identifier]:
        with Session() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != demo_tenant():
                raise HTTPException(404, "Conversation not found")
            outbox_rows = list(session.scalars(select(Outbox).where(Outbox.conversation_id == identifier)))
            obs = session.get(ShipmentObservation, (row.tenant_id, row.awb))
            return build_explanation(row, outbox_rows, obs.status if obs else None)


@router.get("/conversations/{identifier}/memory", dependencies=[Depends(authorize)])
async def get_memory(identifier: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    async with eval_api.conversation_locks[identifier]:
        with Session() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != demo_tenant():
                raise HTTPException(404, "Conversation not found")
            history = memory.entries(session, row)
            return {"latest": history[0]["facts"] if history else {}, "entries": history}


@router.delete("/conversations/{identifier}/memory", dependencies=[Depends(authorize)])
async def delete_memory(identifier: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    async with eval_api.conversation_locks[identifier]:
        with Session.begin() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != demo_tenant():
                raise HTTPException(404, "Conversation not found")
            count = memory.remove(session, row.tenant_id, row.id)
            return {"deleted": count}


def read_transcript(identifier: str, username: str):
    with Session.begin() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != demo_tenant():
            raise HTTPException(404, "Conversation not found")
        messages = []
        for event in row.events:
            if event.get("type") == "opening":
                messages.append({"role": "agent", "text": event["text"]})
            elif event.get("type") == "operator_reply" and "sealed" in event:
                messages.append({"role": "operator", "text": eval_api.unseal(event["sealed"])["text"]})
            elif "transcript_sealed" in event:
                content = eval_api.unseal(event["transcript_sealed"])
                for role in ("customer", "reply"):
                    if role in content:
                        messages.append({"role": "agent" if role == "reply" else role, "text": content[role]})
        row.events = [*row.events, {"type": "transcript_viewed", "username": username,
                                   "at": datetime.now(timezone.utc).isoformat()}]
    return {"messages": messages}


@router.get("/outbox", dependencies=[Depends(authorize)])
def outbox():
    with Session() as session:
        query = select(Outbox).join(Conversation, Outbox.conversation_id == Conversation.id).where(
            Conversation.tenant_id == demo_tenant())
        return [{"operation": row.key[:12], "conversation_id": row.conversation_id,
                 "action": row.action, "status": row.status}
                for row in session.scalars(query.order_by(Conversation.created_at.desc(), Outbox.key.desc()).limit(200))]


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
        session.execute(update(Outbox).where(Outbox.conversation_id == identifier,
            Outbox.action != "opt_out", Outbox.status == "PENDING", Outbox.attempts == 0).values(status="CANCELLED"))
        row.events = [*row.events, {"type": "human_takeover", "at": datetime.now(timezone.utc).isoformat()}]
        return {"state": row.state}


class DemoFault(BaseModel):
    fault: Literal["wrong_slot", "lost_ack", "none"]


@router.post("/demo/fault", dependencies=[Depends(authorize)])
def demo_fault(body: DemoFault):
    if not get_settings().demo_local_tms:
        raise HTTPException(403, "Local synthetic TMS only")
    from backend.demo_tms import demo_mock
    mock = demo_mock()
    mock.wrong_next_slot = body.fault == "wrong_slot"
    mock.drop_next_ack = body.fault == "lost_ack"
    return {"fault": body.fault}


@router.post("/conversations/{identifier}/verify-correction", dependencies=[Depends(authorize)])
async def verify_correction(identifier: str):
    async with eval_api.conversation_locks[identifier]:
        with Session() as session:
            row = session.get(Conversation, identifier)
            if not row or row.tenant_id != demo_tenant():
                raise HTTPException(404, "Conversation not found")
            scope = (row.tenant_id, row.awb)
        async with eval_api.shipment_locks[scope]:
            return await verify_correction_locked(identifier)


async def verify_correction_locked(identifier: str):
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != demo_tenant():
            raise HTTPException(404, "Conversation not found")
        item = session.scalars(select(Outbox).where(Outbox.conversation_id == identifier,
                                                    Outbox.status == "NEEDS_REVIEW")).first()
        if not item:
            raise HTTPException(409, "No discrepancy to verify")
        payload = eval_api.unseal(item.payload) if "encrypted" in item.payload else item.payload
        credential = eval_api.cipher().decrypt(row.credential.encode()).decode()
        client = TMSClient(get_settings().tms_base_url, credential, eval_api.limiter)
        try:
            shipment = await client.shipment(row.awb)
        finally:
            await client.close()
        if not effect_landed(shipment, item.action, payload):
            raise HTTPException(409, "TMS still differs. Correct the booking in the TMS first.")
        item.status = "SUCCEEDED_RECONCILED"
        if not row.suppressed:
            row.state = "RESOLVED"
        row.events = [*row.events, {"type": "correction_verified", "state": row.state,
            "at": datetime.now(timezone.utc).isoformat()}]
        session.commit()
        return {"state": row.state}

@router.post("/conversations/{identifier}/repair-demo", dependencies=[Depends(authorize)])
def repair_demo(identifier: str):
    if not get_settings().demo_local_tms:
        raise HTTPException(403, "Local synthetic TMS only")
    from backend.demo_tms import demo_mock
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != demo_tenant():
            raise HTTPException(404, "Conversation not found")
        if row.suppressed:
            raise HTTPException(409, "Conversation opted out")
        item = session.scalars(select(Outbox).where(Outbox.conversation_id == identifier,
            Outbox.status == "NEEDS_REVIEW", Outbox.action == "reattempt")).first()
        if not item:
            raise HTTPException(409, "No simulated reattempt discrepancy")
        payload = eval_api.unseal(item.payload)
        shipment = demo_mock().shipments.get(row.awb)
        if not shipment:
            raise HTTPException(404, "Synthetic shipment not found")
        shipment["status"] = "REATTEMPT_SCHEDULED"
        shipment["next_attempt"] = {field: payload[field] for field in ("date", "slot")}
        shipment.setdefault("timeline", []).append({"event": "DEMO_EXTERNAL_CORRECTION"})
    return {"state": "synthetic TMS corrected; verify correction next"}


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
            unresolved = session.scalars(select(Outbox.key).where(
                Outbox.conversation_id == identifier,
                Outbox.status.in_(["PENDING", "IN_FLIGHT", "NEEDS_REVIEW"]))).first()
            if unresolved:
                raise HTTPException(409, "Verify the TMS correction before handback")
            row.state = "COLLECTING_DETAILS"
            row.events = [*row.events, {"type": "handback", "at": datetime.now(timezone.utc).isoformat()}]
            reminded = row.reminder_sent
        from backend import reminders
        reminders.cancel(identifier)
        reminders.schedule(identifier, datetime.now(timezone.utc), reminded)
    return {"state": "COLLECTING_DETAILS"}


@router.get("/simulator/{identifier}/operator-messages", dependencies=[Depends(authorize)])
def operator_messages(identifier: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != demo_tenant():
            raise HTTPException(404, "Conversation not found")
        if row.suppressed:
            return {"messages": []}
        return {"messages": [eval_api.unseal(event["sealed"]) for event in row.events
                             if event.get("type") == "operator_reply"]}


@router.get("/simulator/{identifier}/voice-eligibility", dependencies=[Depends(authorize)])
def voice_eligibility(identifier: str):
    with Session() as session:
        row = session.get(Conversation, identifier)
        if not row or row.tenant_id != demo_tenant():
            raise HTTPException(404, "Conversation not found")
        return {"eligible": not row.suppressed and row.state == "AWAITING_CUSTOMER"}


@router.get("/metrics", dependencies=[Depends(authorize)])
def metrics():
    with Session() as session:
        return calculate(session, demo_tenant())


outcome_task: asyncio.Task | None = None
outcome_status = {"state": "idle", "checked": 0, "errors": 0}


async def refresh_outcomes():
    settings = get_settings()
    tenant = demo_tenant()
    client = TMSClient(settings.tms_base_url, settings.demo_tms_key, eval_api.limiter)
    client.max_rate_wait = None
    client.background = True
    try:
        with Session() as session:
            candidates = set(session.scalars(select(Conversation.awb).join(
                Outbox, Outbox.conversation_id == Conversation.id).where(
                Conversation.tenant_id == tenant, Outbox.status.like("SUCCEEDED%"),
                Outbox.action.in_(["reattempt", "address_update", "prepaid", "rto"]))))
            existing = {r.awb: r.observed_at for r in session.scalars(select(ShipmentObservation).where(
                ShipmentObservation.tenant_id == tenant))}
            awbs = sorted(candidates, key=lambda awb: (awb in existing, str(existing.get(awb, ""))))[:50]
        for awb in awbs:
            try:
                shipment = await client.shipment(awb)
                status = str(shipment.get("status") or "UNKNOWN")[:80]
                with Session.begin() as session:
                    row = session.get(ShipmentObservation, (tenant, awb))
                    if not row:
                        row = ShipmentObservation(tenant_id=tenant, awb=awb, status=status)
                        session.add(row)
                    row.status = status
                    row.observed_at = datetime.now(timezone.utc)
                outcome_status["checked"] += 1
            except httpx.HTTPError:
                outcome_status["errors"] += 1
        outcome_status["state"] = "complete"
    except Exception as error:
        logger.warning("Outcome refresh failed (%s)", type(error).__name__)
        outcome_status["state"] = "failed"
    finally:
        await client.close()


@router.post("/refresh-outcomes", dependencies=[Depends(authorize)])
async def start_outcomes():
    global outcome_task
    demo_tenant()
    if outcome_task is None or outcome_task.done():
        outcome_status.update(state="running", checked=0, errors=0)
        outcome_task = asyncio.create_task(refresh_outcomes())
    return dict(outcome_status)


@router.get("/refresh-outcomes", dependencies=[Depends(authorize)])
def outcomes_progress():
    return dict(outcome_status)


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
    diagnostics.update(inspector_status(identifier))
    return {**response, "inspector": diagnostics}


@router.get("/simulator/{identifier}/inspector-status", dependencies=[Depends(authorize)])
def inspector_status(identifier: str):
    with Session() as session:
        conversation = session.get(Conversation, identifier)
        if not conversation or conversation.tenant_id != demo_tenant():
            raise HTTPException(404, "Conversation not found")
        query = select(Outbox).where(Outbox.conversation_id == identifier)
        return {"state": conversation.state, "outbox": [
            {"operation": row.key[:12], "action": row.action, "status": row.status,
             "attempts": row.attempts, "next_attempt_at": row.next_attempt_at}
            for row in session.scalars(query)]}


async def sync_ndrs():
    settings = get_settings()
    tenant = demo_tenant()
    client = TMSClient(settings.tms_base_url, settings.demo_tms_key, eval_api.limiter)
    client.max_rate_wait = None
    client.background = True
    try:
        credential = eval_api.cipher().encrypt(settings.demo_tms_key.encode()).decode()
        with Session.begin() as session:
            checkpoint = session.get(SyncCheckpoint, tenant)
            if not checkpoint:
                checkpoint = SyncCheckpoint(tenant_id=tenant, next_page=1, processed=0)
                session.add(checkpoint)
            if checkpoint.state == "complete":
                checkpoint.next_page = 1
                checkpoint.processed = 0
            checkpoint.state = "running"
            page_number = checkpoint.next_page
            sync_status["processed"] = checkpoint.processed
        while page_number:
            result = await client.request("GET", "/v1/ndr", params={
                "status": "open", "page": page_number, "per_page": 50})
            rows = result.get("data")
            if not isinstance(rows, list) or any(
                not isinstance(row, dict) or any(not isinstance(row.get(field), str) or not row[field]
                    for field in ("awb", "ndr_id", "reason_code")) for row in rows
            ):
                raise ValueError("Invalid NDR rows")
            next_page = result.get("next_page")
            if next_page is not None and (not isinstance(next_page, int) or next_page <= page_number):
                raise ValueError("Invalid pagination")
            with Session.begin() as session:
                checkpoint = session.get(SyncCheckpoint, tenant)
                awbs = [row["awb"] for row in result["data"]]
                existing = {tuple(item) for item in session.execute(select(Conversation.awb, Conversation.ndr_id).where(
                    Conversation.tenant_id == tenant, Conversation.awb.in_(awbs)))}
                suppressed = set(session.scalars(select(Conversation.awb).where(
                    Conversation.tenant_id == tenant, Conversation.awb.in_(awbs), Conversation.suppressed.is_(True))))
                for row in result["data"]:
                    identity = (row["awb"], row["ndr_id"])
                    if identity not in existing:
                        session.add(Conversation(id=str(uuid.uuid4()), awb=row["awb"], ndr_id=row["ndr_id"],
                                                 credential=credential, tenant_id=tenant, brand=row.get("brand", ""),
                                                 state="OPTED_OUT" if row["awb"] in suppressed else "QUEUED",
                                                 ndr_at=source_timestamp(row.get("attempted_at")),
                                                 suppressed=row["awb"] in suppressed,
                                                 reason_code=row["reason_code"],
                                                 events=[{"type": "ndr_ingested", "at": datetime.now(timezone.utc).isoformat()}]))
                        existing.add(identity)
                checkpoint.processed += len(result["data"])
                checkpoint.next_page = next_page or 1
                checkpoint.state = "running" if next_page else "complete"
                sync_status["processed"] = checkpoint.processed
            page_number = next_page
        sync_status["state"] = "complete"
    except Exception as error:
        logger.warning("NDR sync failed (%s)", type(error).__name__)
        sync_status["state"] = "failed"
        with Session.begin() as session:
            checkpoint = session.get(SyncCheckpoint, tenant)
            if checkpoint:
                checkpoint.state = "failed"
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
    with Session() as session:
        checkpoint = session.get(SyncCheckpoint, demo_tenant())
        if checkpoint and (sync_task is None or sync_task.done()) and checkpoint.state in {"running", "failed"}:
            return {"state": "interrupted" if checkpoint.state == "running" else "failed",
                    "processed": checkpoint.processed, "next_page": checkpoint.next_page}
    return dict(sync_status)


async def poll_ndrs():
    while True:
        await asyncio.sleep(60)
        if get_settings().demo_tms_key:
            await start_sync()


def set_poller(enabled):
    global poller_task
    if enabled and (poller_task is None or poller_task.done()):
        poller_task = asyncio.create_task(poll_ndrs())
    elif not enabled and poller_task is not None:
        poller_task.cancel()
        poller_task = None


class PollerSetting(BaseModel):
    enabled: bool


@router.get("/poller", dependencies=[Depends(authorize)])
def poller_status():
    return {"enabled": poller_task is not None and not poller_task.done(), "interval_seconds": 60}


@router.post("/poller", dependencies=[Depends(authorize)])
async def configure_poller(body: PollerSetting):
    if body.enabled:
        demo_tenant()
    set_poller(body.enabled)
    return poller_status()


def start_services():
    set_poller(get_settings().enable_ndr_poller and bool(get_settings().demo_tms_key))


async def stop_services():
    global poller_task
    pending = [task for task in (poller_task, sync_task, outcome_task) if task is not None]
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    poller_task = None


@router.post("/recover", dependencies=[Depends(authorize)])
async def recover():
    return await recover_pending(demo_tenant())


@router.post("/check-reminders", dependencies=[Depends(authorize)])
def check_reminders():
    from backend.reminders import advance
    return advance(tenant=demo_tenant())
