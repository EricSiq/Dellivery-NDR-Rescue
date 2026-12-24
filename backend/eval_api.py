import json
import uuid
import asyncio
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.agent import CONFIRM_TEMPLATES, is_stop, mask_text, resolve_address, script_language, validate_slot
from backend.config import get_settings
from backend.store import Conversation, Outbox, Session
from backend.tms import RateLimiter, TMSClient, operation_key, reconcile_write
from backend.llm import extract

router = APIRouter(prefix="/api/eval")
limiter = RateLimiter()
conversation_locks = defaultdict(asyncio.Lock)


class StartRequest(BaseModel):
    awb: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    tms_api_key: str = Field(min_length=1, max_length=512)


class MessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


def cipher():
    key = get_settings().encryption_key
    if not key:
        raise HTTPException(503, "Encryption key is not configured")
    return Fernet(key.encode())


def seal(value: dict) -> dict:
    return {"encrypted": cipher().encrypt(json.dumps(value, ensure_ascii=False).encode()).decode()}


def unseal(value: dict) -> dict:
    return json.loads(cipher().decrypt(value["encrypted"].encode()))


def enabled():
    if not get_settings().enable_eval_hooks:
        raise HTTPException(404, "Not found")


OPENINGS = {
    "CUSTOMER_NOT_REACHABLE": "We missed you on your delivery. Would you like to schedule another attempt?",
    "ADDRESS_ISSUE": "Could you confirm your delivery address and landmark?",
    "COD_NOT_READY": "Would you like to switch to prepaid?",
    "CUSTOMER_REFUSED": "Would you like another delivery attempt or to return the shipment?",
    "FUTURE_DELIVERY_REQUESTED": "Which day and time slot would work for delivery?",
}


@router.post("/conversations")
async def start(request: StartRequest):
    enabled()
    encrypted = cipher().encrypt(request.tms_api_key.encode()).decode()
    client = TMSClient(get_settings().tms_base_url, request.tms_api_key, limiter)
    try:
        shipment = await client.shipment(request.awb)
        ndr = await client.request("GET", "/v1/ndr", params={"awb": request.awb})
    finally:
        await client.close()
    rows = ndr.get("data", [])
    if not rows:
        raise HTTPException(404, "NDR not found")
    row = rows[0]
    opening = OPENINGS.get(row.get("reason_code"), "How can we help with your delivery?")
    identifier = str(uuid.uuid4())
    with Session.begin() as session:
        session.add(Conversation(id=identifier, awb=request.awb, ndr_id=row["ndr_id"],
                                 credential=encrypted, reason_code=row.get("reason_code", ""),
                                 brand=row.get("brand", shipment.get("brand", "")),
                                 events=[{"type": "opening", "text": opening}]))
    return {"conversation_id": identifier, "messages": [{"text": opening}]}


@router.post("/conversations/{identifier}/messages")
async def message(identifier: str, request: MessageRequest):
    async with conversation_locks[identifier]:
        return await process_message(identifier, request)


async def process_message(identifier: str, request: MessageRequest):
    enabled()
    with Session() as session:
        conversation = session.get(Conversation, identifier)
        if not conversation:
            raise HTTPException(404, "Conversation not found")
        key = cipher().decrypt(conversation.credential.encode()).decode()
        client = TMSClient(get_settings().tms_base_url, key, limiter)
        try:
            if is_stop(request.text):
                if conversation.suppressed:
                    return {"messages": []}
                conversation.suppressed = True
                conversation.state = "OPTED_OUT"
                operation = operation_key(key, conversation.awb, conversation.ndr_id, "opt_out", {})
                session.add(Outbox(key=operation, conversation_id=identifier, action="opt_out", payload={}))
                session.commit()
                result = await reconcile_write(client, conversation.awb, "opt_out", {}, operation)
                session.get(Outbox, operation).status = result
                reply = "You have been opted out. We will not message you again."
            elif conversation.suppressed or conversation.state in {"RESOLVED", "CLOSED_POLITELY", "HUMAN_TAKEOVER"}:
                return {"messages": []}
            elif request.text.strip().lower() in {"yes", "yes correct", "haan sahi hai", "हाँ, सही है", "ஆம், சரி"} and conversation.pending:
                action = conversation.pending["action"]
                payload = unseal(conversation.pending["payload"])
                if action == "reattempt":
                    target = date.fromisoformat(payload["date"])
                    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
                    if not 0 <= (target - today).days <= 3 or target.weekday() == 6:
                        conversation.pending = None
                        conversation.state = "COLLECTING_DETAILS"
                        session.commit()
                        return {"messages": [{"text": "That slot has expired. Please choose a new day."}]}
                operation = operation_key(key, conversation.awb, conversation.ndr_id, action, payload)
                if not session.get(Outbox, operation):
                    session.add(Outbox(key=operation, conversation_id=identifier, action=action, payload=seal(payload)))
                conversation.state = "WRITING_TO_TMS"
                session.commit()
                result = await reconcile_write(client, conversation.awb, action, payload, operation)
                session.get(Outbox, operation).status = result
                conversation.pending = None
                conversation.state = "RESOLVED"
                reply = "Your confirmed request has been recorded."
            else:
                shipment = await client.shipment(conversation.awb)
                address = shipment.get("address") or {}
                safe = mask_text(request.text, [address.get("line1", ""), address.get("landmark", "")])
                try:
                    result = await extract(safe, {"state": conversation.state})
                    action = result.intent
                    entities = result.entities
                    payload = None
                    if action == "fake_attempt_claim" and conversation.reason_code in {
                        "CUSTOMER_REFUSED", "CUSTOMER_NOT_REACHABLE"
                    }:
                        conversation.suspected_fake_attempt = True
                        conversation.events = [*conversation.events, {
                            "type": "unverified_customer_claim", "claim": "Rider did not call or visit"
                        }]
                        conversation.pending = None
                        conversation.state = "COLLECTING_DETAILS"
                        reply = "We can help arrange another attempt. Which day and slot work for you?"
                        conversation.events = [*conversation.events, {"type": "turn", "reply": reply}]
                        session.commit()
                        return {"messages": [{"text": reply}]}
                    if action == "reattempt":
                        payload = validate_slot(int(entities["day_offset"]), entities["slot"])
                    elif action == "address_update":
                        pin = str(entities.get("pincode", ""))
                        if len(pin) == 6 and pin.isdigit():
                            payload = resolve_address(entities, shipment, await client.pincode(pin))
                    elif action == "prepaid":
                        payload = {"mode": "prepaid"}
                    elif action == "rto":
                        payload = {"reason": "Customer confirmed return"}
                    if payload is not None:
                        conversation.pending = {"action": action, "payload": seal(payload)}
                        conversation.state = "AWAITING_CONFIRMATION"
                        language = script_language(request.text)
                        label = CONFIRM_TEMPLATES.get(language, CONFIRM_TEMPLATES["en"])
                        reply = f"{label}: {json.dumps(payload, ensure_ascii=False)}"
                    else:
                        conversation.pending = None
                        conversation.state = "CLOSED_POLITELY" if action == "abuse" else "COLLECTING_DETAILS"
                        reply = "Please tell us how we can help with your delivery."
                except (ValueError, KeyError, TypeError):
                    conversation.pending = None
                    reply = "Please clarify your delivery request."
            conversation.events = [*conversation.events, {"type": "turn", "state": conversation.state,
                                                           "language": script_language(request.text)}]
            session.commit()
            return {"messages": [{"text": reply}]}
        finally:
            await client.close()
