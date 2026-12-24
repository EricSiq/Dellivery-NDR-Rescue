import json
import hashlib
import uuid
import asyncio
import httpx
from collections import defaultdict
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from backend.agent import (CONFIRM_TEMPLATES, is_stop, is_confirmation, private_prompt, restore_entities,
                           resolve_address, script_language, validate_slot, REPLIES, POLICY_REPLIES, reply_for)
from backend.config import get_settings
from backend.store import Conversation, Outbox, Session
from backend.tms import RateLimiter, TMSClient, effect_landed, operation_key, reconcile_write
from backend.llm import extract
from backend.diagnostics import trace
from backend.policy import action_allowed, get_policy, opening_tone
from backend.clock import today_ist

router = APIRouter(prefix="/api/eval")
limiter = RateLimiter()
conversation_locks = defaultdict(asyncio.Lock)
shipment_locks = defaultdict(asyncio.Lock)


def tenant_id(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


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


async def execute_outbox(session, client, conversation, operation, action, payload):
    item = session.get(Outbox, operation)
    if item.status.startswith("SUCCEEDED"):
        return item.status
    item.status = "IN_FLIGHT"
    session.commit()
    def record_attempt():
        item.attempts += 1
        session.commit()
    try:
        if item.attempts:
            shipment = await client.shipment(conversation.awb)
            if effect_landed(shipment, action, payload):
                item.status = "SUCCEEDED_RECONCILED"
                session.commit()
                return item.status
        result = await reconcile_write(client, conversation.awb, action, payload, operation,
                                       record_attempt, item.attempts)
    except RuntimeError:
        item.status = "DEAD_LETTER"
        session.commit()
        raise HTTPException(503, "TMS write requires operator review") from None
    except httpx.HTTPError as error:
        permanent = isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500 and error.response.status_code != 429
        item.status = "DEAD_LETTER" if permanent else "PENDING"
        session.commit()
        if not permanent:
            from backend.recovery import schedule
            schedule(operation)
        raise HTTPException(503, "TMS outcome pending reconciliation") from None
    item.status = result
    session.commit()
    return result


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

LOCAL_OPENINGS = {
    "hi": {
        "CUSTOMER_NOT_REACHABLE": "आपकी डिलीवरी नहीं हो पाई। क्या हम दोबारा प्रयास करें?",
        "ADDRESS_ISSUE": "कृपया अपना डिलीवरी पता और पास की पहचान बताएं।",
        "COD_NOT_READY": "क्या आप ऑनलाइन भुगतान करना चाहेंगे?",
        "CUSTOMER_REFUSED": "क्या आप दोबारा डिलीवरी चाहेंगे या सामान वापस भेजना है?",
        "FUTURE_DELIVERY_REQUESTED": "डिलीवरी के लिए कौन सा दिन और समय सुविधाजनक होगा?",
    },
    "ta": {
        "CUSTOMER_NOT_REACHABLE": "உங்கள் டெலிவரி நடைபெறவில்லை. மீண்டும் முயற்சிக்கலாமா?",
        "ADDRESS_ISSUE": "உங்கள் டெலிவரி முகவரியையும் அருகிலுள்ள அடையாளத்தையும் தெரிவிக்கவும்.",
        "COD_NOT_READY": "ஆன்லைனில் பணம் செலுத்த விரும்புகிறீர்களா?",
        "CUSTOMER_REFUSED": "மீண்டும் டெலிவரி வேண்டுமா அல்லது பொருளைத் திருப்பி அனுப்ப வேண்டுமா?",
        "FUTURE_DELIVERY_REQUESTED": "எந்த நாள் மற்றும் நேரம் உங்களுக்கு வசதியாக இருக்கும்?",
    },
    "hinglish": {
        "CUSTOMER_NOT_REACHABLE": "Aapki delivery nahi ho paayi. Kya dobara try karein?",
        "ADDRESS_ISSUE": "Apna delivery address aur landmark bata dijiye.",
        "COD_NOT_READY": "Kya aap online payment karna chahenge?",
        "CUSTOMER_REFUSED": "Dobara delivery chahiye ya parcel return karna hai?",
        "FUTURE_DELIVERY_REQUESTED": "Delivery ke liye kaunsa din aur time theek rahega?",
    },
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
    language = (row.get("customer") or {}).get("preferred_language") or "en"
    language = {"english": "en", "hindi": "hi", "tamil": "ta"}.get(language.lower(), language.lower())
    if language not in REPLIES:
        language = "en"
    opening = LOCAL_OPENINGS.get(language, OPENINGS).get(
        row.get("reason_code"), "How can we help with your delivery?")
    identifier = str(uuid.uuid4())
    tenant = tenant_id(request.tms_api_key)
    with Session.begin() as session:
        prior = session.scalars(select(Conversation.id).where(Conversation.tenant_id == tenant,
                    Conversation.awb == request.awb, Conversation.suppressed.is_(True))).first()
        suppressed = bool(prior or shipment.get("opted_out"))
        brand = row.get("brand", shipment.get("brand", ""))
        opening = opening_tone(opening, get_policy(session, tenant, brand)["tone"], language)
        queued = session.scalars(select(Conversation).where(Conversation.tenant_id == tenant,
            Conversation.awb == request.awb, Conversation.ndr_id == row["ndr_id"],
            Conversation.state == "QUEUED")).first()
        if queued:
            identifier = queued.id
            queued.suppressed = suppressed
            queued.state = "OPTED_OUT" if suppressed else "AWAITING_CUSTOMER"
            queued.created_at = datetime.now(timezone.utc)
            queued.brand = brand
            if not suppressed:
                queued.events = [*queued.events, {"type": "opening", "text": opening, "language": language}]
        else:
            session.add(Conversation(id=identifier, awb=request.awb, ndr_id=row["ndr_id"],
                                     credential=encrypted, tenant_id=tenant, suppressed=suppressed,
                                     state="OPTED_OUT" if suppressed else "AWAITING_CUSTOMER",
                                     reason_code=row.get("reason_code", ""), brand=brand,
                                     events=[] if suppressed else [{"type": "opening", "text": opening, "language": language}]))
    if not suppressed:
        from backend import reminders
        reminders.schedule(identifier, datetime.now(timezone.utc))
    return {"conversation_id": identifier, "messages": [] if suppressed else [{"text": opening}]}


@router.post("/conversations/{identifier}/messages")
async def message(identifier: str, request: MessageRequest):
    async with conversation_locks[identifier]:
        with Session() as session:
            row = session.get(Conversation, identifier)
            if not row:
                raise HTTPException(404, "Conversation not found")
            scope = (row.tenant_id, row.awb)
        async with shipment_locks[scope]:
            return await process_message(identifier, request)


async def process_message(identifier: str, request: MessageRequest):
    enabled()
    with Session() as session:
        conversation = session.get(Conversation, identifier)
        if not conversation:
            raise HTTPException(404, "Conversation not found")
        key = cipher().decrypt(conversation.credential.encode()).decode()
        client = TMSClient(get_settings().tms_base_url, key, limiter)
        language = script_language(request.text)
        previous_language = next((event["language"] for event in reversed(conversation.events)
                                  if "language" in event), language)
        if language == "en" and previous_language == "hinglish":
            language = "hinglish"
        try:
            if is_stop(request.text):
                if conversation.suppressed:
                    return {"messages": []}
                conversation.suppressed = True
                conversation.state = "OPTED_OUT"
                peers = select(Conversation.id).where(Conversation.tenant_id == conversation.tenant_id,
                                                      Conversation.awb == conversation.awb)
                session.execute(update(Conversation).where(Conversation.id.in_(peers)).values(
                    suppressed=True, state="OPTED_OUT", pending=None))
                session.execute(update(Outbox).where(Outbox.conversation_id.in_(peers),
                    Outbox.action != "opt_out", Outbox.status == "PENDING").values(status="CANCELLED"))
                operation = operation_key(key, conversation.awb, conversation.ndr_id, "opt_out", {})
                session.add(Outbox(key=operation, conversation_id=identifier, action="opt_out", payload={}))
                session.commit()
                try:
                    await execute_outbox(session, client, conversation, operation, "opt_out", {})
                except HTTPException:
                    pass
                reply = REPLIES[previous_language]["stop"] if script_language(request.text) == "en" else reply_for(request.text, "stop")
            elif conversation.state == "HUMAN_TAKEOVER" and not conversation.suppressed:
                masked, _ = private_prompt(request.text)
                conversation.events = [*conversation.events, {"type": "customer_during_takeover",
                    "customer": masked, "at": datetime.now(timezone.utc).isoformat()}]
                session.commit()
                return {"messages": []}
            elif conversation.suppressed or conversation.state in {"RESOLVED", "CLOSED_POLITELY"}:
                return {"messages": []}
            elif is_confirmation(request.text) and conversation.pending:
                action = conversation.pending["action"]
                payload = unseal(conversation.pending["payload"])
                if not action_allowed(session, conversation, action):
                    conversation.pending = None
                    conversation.state = "COLLECTING_DETAILS"
                    session.commit()
                    return {"messages": [{"text": reply_for(request.text, "clarify")}]}
                if action == "reattempt":
                    target = date.fromisoformat(payload["date"])
                    today = today_ist()
                    if not 0 <= (target - today).days <= 3 or target.weekday() == 6:
                        conversation.pending = None
                        conversation.state = "COLLECTING_DETAILS"
                        session.commit()
                        return {"messages": [{"text": REPLIES[previous_language]["expired"]}]}
                operation = operation_key(key, conversation.awb, conversation.ndr_id, action, payload)
                if not session.get(Outbox, operation):
                    session.add(Outbox(key=operation, conversation_id=identifier, action=action, payload=seal(payload)))
                conversation.state = "WRITING_TO_TMS"
                session.commit()
                await execute_outbox(session, client, conversation, operation, action, payload)
                conversation.pending = None
                conversation.state = "RESOLVED"
                reply = REPLIES[previous_language]["recorded"]
            else:
                shipment = await client.shipment(conversation.awb)
                address = shipment.get("address") or {}
                safe, vault = private_prompt(request.text)
                try:
                    settings = get_settings()
                    if not settings.gemini_api_key and not (settings.groq_api_key and settings.groq_model):
                        from backend.rules import classify
                        result = classify(request.text)
                        trace("masked_input", safe)
                        trace("structured_output", {"intent": result.intent, "detected_language": result.detected_language})
                        trace("provider", "local rules")
                    else:
                        try:
                            result = await extract(safe, {"state": conversation.state})
                        except ValueError:
                            from backend.rules import classify
                            result = classify(request.text)
                            trace("provider", "local rules after model unavailable")
                            trace("structured_output", {"intent": result.intent,
                                                        "detected_language": result.detected_language})
                    action = result.intent
                    entities = restore_entities(result.entities, vault)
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
                        reply = reply_for(request.text, "fake")
                        conversation.events = [*conversation.events, {"type": "turn", "reply": reply,
                            "customer": safe, "language": language, "at": datetime.now(timezone.utc).isoformat()}]
                        session.commit()
                        return {"messages": [{"text": reply}]}
                    if action == "reattempt":
                        payload = validate_slot(int(entities["day_offset"]), entities["slot"])
                    elif action == "address_update":
                        pin = str(entities.get("pincode", ""))
                        for field in ("line1", "landmark", "city"):
                            if entities.get(field) and str(entities[field]).casefold() not in request.text.casefold():
                                raise ValueError("Address must come from the customer")
                        if pin and pin not in request.text:
                            raise ValueError("Pincode must come from the customer")
                        if len(pin) == 6 and pin.isdigit():
                            pin_result = await client.pincode(pin)
                            trace("pincode_check", {"valid": pin_result.get("valid"),
                                                    "serviceable": pin_result.get("serviceable")})
                            payload = resolve_address(entities, shipment, pin_result)
                    elif action == "prepaid":
                        payload = {"mode": "prepaid"}
                    elif action == "rto":
                        payload = {"reason": "Customer confirmed return"}
                    if payload is not None and not action_allowed(session, conversation, action):
                        payload = None
                    if payload is not None:
                        conversation.pending = {"action": action, "payload": seal(payload)}
                        conversation.state = "AWAITING_CONFIRMATION"
                        label = CONFIRM_TEMPLATES.get(language, CONFIRM_TEMPLATES["en"])
                        reply = f"{label}: {json.dumps(payload, ensure_ascii=False)}"
                    else:
                        conversation.pending = None
                        conversation.state = "CLOSED_POLITELY" if action == "abuse" else "COLLECTING_DETAILS"
                        reply = POLICY_REPLIES[language].get(action, reply_for(request.text, "clarify"))
                except (ValueError, KeyError, TypeError):
                    conversation.pending = None
                    reply = reply_for(request.text, "details")
            masked_customer, _ = private_prompt(request.text)
            audit_reply = reply.split(": {", 1)[0] if conversation.state == "AWAITING_CONFIRMATION" else reply
            conversation.events = [*conversation.events, {"type": "turn", "state": conversation.state,
                                                           "customer": masked_customer, "reply": audit_reply,
                                                           "at": datetime.now(timezone.utc).isoformat(),
                                                           "language": language,
                                                           "usage": result.usage if "result" in locals() else {}}]
            session.commit()
            return {"messages": [{"text": reply}]}
        finally:
            await client.close()
