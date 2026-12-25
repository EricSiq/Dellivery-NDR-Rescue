import json
import hashlib
import uuid
import asyncio
import httpx
from datetime import date, datetime, timedelta, timezone

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from backend.agent import (CONFIRM_TEMPLATES, Extraction, has_city_conflict, is_stop, is_confirmation, is_instruction_attack, private_prompt, restore_entities, masked_extraction,
                           resolve_address, normalize_pincode, script_language, validate_slot, REPLIES, POLICY_REPLIES)
from backend.config import get_settings
from backend.store import Conversation, Outbox, Session
from backend.tms import RateLimiter, TMSClient, WriteDiscrepancy, effect_landed, operation_key, reconcile_write, retry_after_seconds
from backend.llm import extract
from backend.diagnostics import trace
from backend.policy import action_allowed, effective_language, get_policy, opening_tone
from backend.clock import source_timestamp, today_ist
from backend.locks import LockPool
from backend import memory
from backend.coordination import DatabaseRateLimiter, lock_shipment_xact, transition_conversation_cas
from backend.explain import POLICY_VERSION

router = APIRouter(prefix="/api/eval")
limiter = RateLimiter()
_db_limiter = None


def get_limiter():
    global _db_limiter
    if (get_settings().coordinator_mode or "local").strip().lower() == "database":
        if _db_limiter is None or _db_limiter.sessions is not Session:
            _db_limiter = DatabaseRateLimiter(Session)
        return _db_limiter
    return limiter
conversation_locks = LockPool()
shipment_locks = LockPool()


def tenant_id(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class StartRequest(BaseModel):
    awb: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")
    tms_api_key: str = Field(min_length=1, max_length=512)


class MessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    expected_version: int | None = Field(default=None, ge=0)


from backend.crypto import cipher, seal, unseal


def draft_details(conversation, action):
    pending = conversation.pending or {}
    if pending.get("draft_action") != action:
        return {}
    return unseal(pending["draft"])


def reattempt_details(entities, previous):
    """Retain an absolute IST date when the customer supplies details over time."""
    details = dict(previous)
    if "day_offset" in entities:
        offset = int(entities["day_offset"])
        if not 0 <= offset <= 3:
            raise ValueError("Invalid delivery date")
        details["date"] = (today_ist() + timedelta(days=offset)).isoformat()
    if "slot" in entities:
        if entities["slot"] not in {"morning", "afternoon", "evening"}:
            raise ValueError("Invalid delivery slot")
        details["slot"] = entities["slot"]
    if "date" in details and "slot" in details:
        offset = (date.fromisoformat(details["date"]) - today_ist()).days
        return details, validate_slot(offset, details["slot"])
    return details, None


def action_summary(action, payload):
    """Safe audit fields for the Ops timeline."""
    summary = {"action": action}
    if action == "reattempt":
        summary.update({field: payload[field] for field in ("date", "slot") if field in payload})
    elif action == "address_update":
        summary["fields_present"] = [field for field in ("line1", "landmark", "city", "pincode") if payload.get(field)]
    return summary


def audit_event(kind, **fields):
    return {"type": kind, "at": datetime.now(timezone.utc).isoformat(), **fields}


class WriteSuppressed(Exception):
    pass


def complete_write(session, conversation, item):
    # Persist the outcome and state together, including after reconciliation.
    lock_shipment_xact(session, conversation.tenant_id, conversation.awb)
    session.refresh(conversation, attribute_names=["suppressed", "state", "version"])
    if item.action != "opt_out" and not conversation.suppressed and conversation.state != "HUMAN_TAKEOVER":
        conversation.state = "RESOLVED"
        conversation.pending = None
        conversation.version = int(conversation.version or 0) + 1
    session.commit()
    if conversation.state == "RESOLVED":
        from backend import reminders
        reminders.cancel(conversation.id)


async def execute_outbox(session, client, conversation, operation, action, payload):
    item = session.get(Outbox, operation)
    if item.status.startswith("SUCCEEDED"):
        complete_write(session, conversation, item)
        return item.status
    if item.status in {"DEAD_LETTER", "CANCELLED", "NEEDS_REVIEW"}:
        raise HTTPException(503, "TMS write requires operator review")
    due = item.next_attempt_at
    if due and due.tzinfo is None:
        due = due.replace(tzinfo=timezone.utc)
    if due and due > datetime.now(timezone.utc):
        raise HTTPException(503, "TMS write is waiting for reconciliation")
    item.status = "IN_FLIGHT"
    session.commit()
    def record_attempt():
        if action != "opt_out":
            session.refresh(conversation, attribute_names=["suppressed", "state"])
            if conversation.suppressed or conversation.state == "HUMAN_TAKEOVER":
                raise WriteSuppressed()
        item.attempts += 1
        session.commit()
    try:
        if item.attempts or action == "reattempt":
            shipment = await client.shipment(conversation.awb)
            if effect_landed(shipment, action, payload, key=operation, pre_timeline_count=item.pre_timeline_count):
                item.status = "SUCCEEDED_RECONCILED"
                item.next_attempt_at = None
                complete_write(session, conversation, item)
                return item.status
            if action == "reattempt" and (shipment.get("status") == "REATTEMPT_SCHEDULED" or shipment.get("next_attempt")):
                raise WriteDiscrepancy(action, payload, shipment)
            if item.pre_timeline_count is None and isinstance(shipment.get("timeline"), list):
                item.pre_timeline_count = len(shipment["timeline"])
                session.commit()
        result = await reconcile_write(client, conversation.awb, action, payload, operation,
                                       record_attempt, item.attempts,
                                       pre_timeline_count=item.pre_timeline_count)
    except RuntimeError:
        item.status = "DEAD_LETTER"
        session.commit()
        raise HTTPException(503, "TMS write requires operator review") from None
    except WriteDiscrepancy as error:
        item.status = "NEEDS_REVIEW"
        session.refresh(conversation)
        conversation.pending = None
        if not conversation.suppressed:
            conversation.state = "HUMAN_TAKEOVER"
        conversation.events = [*conversation.events, {"type": "write_discrepancy", **error.evidence,
            "at": datetime.now(timezone.utc).isoformat()}]
        session.commit()
        return item.status
    except asyncio.CancelledError:
        item.status = "PENDING"
        item.next_attempt_at = datetime.now(timezone.utc) + timedelta(seconds=30)
        session.commit()
        from backend.recovery import schedule
        schedule(operation)
        raise
    except WriteSuppressed:
        item.status = "PENDING"
        session.commit()
        from backend.recovery import schedule
        schedule(operation)
        raise HTTPException(409, "Automation stopped") from None
    except httpx.HTTPError as error:
        permanent = isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500 and error.response.status_code != 429
        item.status = "DEAD_LETTER" if permanent else "PENDING"
        delay = max(30, retry_after_seconds(error.response)) if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 429 else 30
        item.next_attempt_at = None if permanent else datetime.now(timezone.utc) + timedelta(seconds=delay)
        session.commit()
        if not permanent:
            from backend.recovery import schedule
            schedule(operation, delay)
        raise HTTPException(503, "TMS outcome pending reconciliation") from None
    item.status = result
    item.next_attempt_at = None
    complete_write(session, conversation, item)
    return result


def enabled():
    settings = get_settings()
    if (settings.auth_mode or "demo").strip().lower() == "production" or not settings.enable_eval_hooks:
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
    client = TMSClient(get_settings().tms_base_url, request.tms_api_key, get_limiter())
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
    raw_lang = language.strip().lower()
    base_lang = raw_lang if raw_lang == "hinglish" else raw_lang.split("-", 1)[0]
    language = {"english": "en", "hindi": "hi", "tamil": "ta"}.get(base_lang, base_lang)
    if language not in REPLIES:
        language = "en"
    identifier = str(uuid.uuid4())
    tenant = tenant_id(request.tms_api_key)
    with Session.begin() as session:
        lock_shipment_xact(session, tenant_id(request.tms_api_key), request.awb)
        prior = session.scalars(select(Conversation.id).where(Conversation.tenant_id == tenant,
                    Conversation.awb == request.awb, Conversation.suppressed.is_(True))).first()
        suppressed = bool(prior or shipment.get("opted_out"))
        brand = row.get("brand", shipment.get("brand", ""))
        language = effective_language(session, tenant, brand, language)
        opening = LOCAL_OPENINGS.get(language, OPENINGS).get(
            row.get("reason_code"), "How can we help with your delivery?")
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
            queued.ndr_at = source_timestamp(row.get("attempted_at"))
            if not suppressed:
                queued.events = [*queued.events, audit_event("opening", text=opening, language=language)]
        else:
            session.add(Conversation(id=identifier, awb=request.awb, ndr_id=row["ndr_id"],
                                     credential=encrypted, tenant_id=tenant, suppressed=suppressed,
                                     state="OPTED_OUT" if suppressed else "AWAITING_CUSTOMER",
                                     reason_code=row.get("reason_code", ""), brand=brand,
                                     ndr_at=source_timestamp(row.get("attempted_at")),
                                     events=[] if suppressed else [audit_event("opening", text=opening, language=language)]))
    if not suppressed:
        from backend import reminders
        reminders.schedule(identifier, datetime.now(timezone.utc))
    return {"conversation_id": identifier, "messages": [] if suppressed else [{"text": opening}]}


@router.post("/conversations/{identifier}/messages")
async def message(identifier: str, request: MessageRequest):
    enabled()
    if is_stop(request.text):
        return await stop_conversation(identifier, request.text)
    async with conversation_locks[identifier]:
        with Session() as session:
            row = session.get(Conversation, identifier)
            if not row:
                raise HTTPException(404, "Conversation not found")
            scope = (row.tenant_id, row.awb)
        async with shipment_locks[scope]:
            return await process_message(identifier, request)


async def stop_conversation(identifier, text):
    # Persist suppression before waiting for any in-flight turn or TMS request.
    with Session.begin() as session:
        row = session.get(Conversation, identifier)
        if not row:
            raise HTTPException(404, "Conversation not found")
        if row.suppressed:
            return {"messages": []}
        encrypted_key = row.credential
        language = next((e["language"] for e in reversed(row.events) if "language" in e), "en")
        if script_language(text) != "en":
            language = script_language(text)
        scope = (row.tenant_id, row.awb)
        operation = operation_key(row.tenant_id, row.awb, row.ndr_id, "opt_out", {})
        lock_shipment_xact(session, row.tenant_id, row.awb)
        peers = select(Conversation.id).where(Conversation.tenant_id == row.tenant_id, Conversation.awb == row.awb)
        peer_ids = list(session.scalars(peers))
        session.execute(
            update(Conversation)
            .where(Conversation.id.in_(peers))
            .values(suppressed=True, state="OPTED_OUT", pending=None, version=Conversation.version + 1),
            execution_options={"synchronize_session": False},
        )
        session.refresh(row)
        session.execute(update(Outbox).where(Outbox.conversation_id.in_(peers),
            Outbox.action != "opt_out", Outbox.status == "PENDING", Outbox.attempts == 0).values(status="CANCELLED"))
        event = {"type": "opt_out_requested", "state": "OPTED_OUT", "language": language,
                 "at": datetime.now(timezone.utc).isoformat()}
        try:
            event["transcript_sealed"] = seal({"customer": text,
                "reply": REPLIES.get(language, REPLIES["en"])["stop"]})
        except (ValueError, HTTPException):
            # Suppression must survive an unavailable encryption key.
            pass
        row.events = [*row.events, event]
        for peer in session.scalars(select(Conversation).where(Conversation.id.in_(peer_ids))):
            peer_language = next((event["language"] for event in reversed(peer.events) if "language" in event), language)
            memory.record(session, peer, "stop", peer_language, "opt_out")
        if not session.get(Outbox, operation):
            session.add(Outbox(key=operation, conversation_id=identifier, action="opt_out", payload={}))
    from backend import reminders
    for peer_id in peer_ids:
        reminders.cancel(peer_id)
    async with conversation_locks[identifier]:
        async with shipment_locks[scope]:
            with Session() as session:
                row = session.get(Conversation, identifier)
                try:
                    key = cipher().decrypt(encrypted_key.encode()).decode()
                except (InvalidToken, ValueError, HTTPException):
                    item = session.get(Outbox, operation)
                    item.status = "DEAD_LETTER"
                    session.commit()
                    return {"messages": [{"text": REPLIES.get(language, REPLIES["en"])["stop"]}]}
                client = TMSClient(get_settings().tms_base_url, key, get_limiter())
                try:
                    await execute_outbox(session, client, row, operation, "opt_out", {})
                except HTTPException:
                    pass
                finally:
                    await client.close()
    return {"messages": [{"text": REPLIES.get(language, REPLIES["en"])["stop"]}]}


async def process_message(identifier: str, request: MessageRequest, *, internal: bool = False):
    if not internal:
        enabled()
    with Session() as session:
        conversation = session.get(Conversation, identifier)
        if not conversation:
            raise HTTPException(404, "Conversation not found")
        key = cipher().decrypt(conversation.credential.encode()).decode()
        client = TMSClient(get_settings().tms_base_url, key, get_limiter())
        language = script_language(request.text)
        previous_language = next((event["language"] for event in reversed(conversation.events)
                                  if "language" in event), language)
        if language == "en" and previous_language == "hinglish":
            language = "hinglish"
        result = outcome = action = payload = None
        try:
            if conversation.state == "HUMAN_TAKEOVER" and not conversation.suppressed:
                masked, _ = private_prompt(request.text)
                conversation.events = [*conversation.events, {"type": "customer_during_takeover",
                    "customer": masked, "transcript_sealed": seal({"customer": request.text}),
                    "at": datetime.now(timezone.utc).isoformat()}]
                session.commit()
                return {"messages": []}
            elif conversation.suppressed or conversation.state in {"RESOLVED", "CLOSED_POLITELY"}:
                return {"messages": []}
            elif request.expected_version is not None and int(conversation.version or 0) != request.expected_version:
                raise HTTPException(409, "Conversation state changed concurrently")
            elif is_confirmation(request.text) and (conversation.pending or {}).get("action"):
                action = conversation.pending["action"]
                payload = unseal(conversation.pending["payload"])
                if not action_allowed(session, conversation, action):
                    conversation.pending = None
                    conversation.state = "COLLECTING_DETAILS"
                    conversation.events = [*conversation.events, audit_event("policy_outcome",
                        rule="brand_policy", result="blocked", action=action, policy_version=POLICY_VERSION)]
                    session.commit()
                    return {"messages": [{"text": REPLIES[previous_language]["clarify"]}]}
                if action == "reattempt":
                    target = date.fromisoformat(payload["date"])
                    today = today_ist()
                    if not 0 <= (target - today).days <= 3 or target.weekday() == 6:
                        conversation.pending = None
                        conversation.state = "COLLECTING_DETAILS"
                        conversation.events = [*conversation.events, audit_event("policy_outcome",
                            rule="reattempt_window",
                            result="sunday_unavailable" if target.weekday() == 6 else "expired",
                            action="reattempt", date=payload["date"], policy_version=POLICY_VERSION)]
                        session.commit()
                        return {"messages": [{"text": REPLIES[previous_language]["expired"]}]}
                operation = operation_key(conversation.tenant_id, conversation.awb, conversation.ndr_id, action, payload)
                unresolved = session.scalars(select(Outbox).join(Conversation,
                    Outbox.conversation_id == Conversation.id).where(
                    Conversation.tenant_id == conversation.tenant_id, Conversation.awb == conversation.awb,
                    Outbox.status.in_(["PENDING", "IN_FLIGHT", "NEEDS_REVIEW"]))).first()
                if unresolved:
                    if unresolved.key == operation and unresolved.status in {"PENDING", "IN_FLIGHT"}:
                        raise HTTPException(503, "TMS outcome pending reconciliation")
                    conversation.pending = None
                    conversation.state = "HUMAN_TAKEOVER"
                    session.commit()
                    return {"messages": [{"text": REPLIES[previous_language]["review"]}]}
                if not session.get(Outbox, operation):
                    session.add(Outbox(key=operation, conversation_id=identifier, action=action, payload=seal(payload)))
                if not transition_conversation_cas(
                    session, identifier, int(conversation.version or 0),
                    state="WRITING_TO_TMS",
                    events=[*conversation.events, audit_event("customer_confirmation",
                        operation=operation[:12], **action_summary(action, payload))],
                ):
                    session.rollback()
                    raise HTTPException(409, "Conversation state changed concurrently")
                session.commit()
                session.refresh(conversation)
                outcome = await execute_outbox(session, client, conversation, operation, action, payload)
                session.refresh(conversation)
                if conversation.suppressed:
                    return {"messages": []}
                conversation.events = [*conversation.events, audit_event("write_result",
                    operation=operation[:12], status=outcome, action=action)]
                conversation.pending = None
                if outcome == "NEEDS_REVIEW":
                    conversation.state = "HUMAN_TAKEOVER"
                    reply = REPLIES[previous_language]["review"]
                else:
                    conversation.state = "RESOLVED"
                    reply = REPLIES[previous_language]["recorded"]
                    if action == "prepaid":
                        try:
                            latest = await client.shipment(conversation.awb)
                            link = str(latest.get("payment_link") or "")
                            if link.startswith("https://"):
                                reply = f"{reply} {link}"
                        except httpx.HTTPError:
                            pass
            else:
                # A new turn supersedes a proposal before any network call.
                # Otherwise a failed read could leave the old action confirmable.
                if (conversation.pending or {}).get("action"):
                    conversation.pending = None
                    conversation.state = "COLLECTING_DETAILS"
                    conversation.version = int(conversation.version or 0) + 1
                    session.commit()
                shipment = await client.shipment(conversation.awb)
                session.refresh(conversation)
                if conversation.suppressed:
                    return {"messages": []}
                safe, vault = private_prompt(request.text)
                draft_action = (conversation.pending or {}).get("draft_action")
                draft = None
                invalid_pincode = False
                city_required = False
                city_conflict = False
                window_error = None
                try:
                    settings = get_settings()
                    if is_instruction_attack(request.text):
                        result = Extraction(detected_language=language, intent="unknown",
                                            usage={"provider": "local safety"})
                        trace("provider", "local safety")
                    elif not settings.gemini_api_key and not (settings.groq_api_key and settings.groq_model):
                        from backend.rules import classify
                        result = classify(request.text, draft_action)
                        trace("masked_input", safe)
                        trace("structured_output", masked_extraction(result))
                        trace("provider", "local rules")
                    else:
                        try:
                            result = await extract(safe, {"state": conversation.state, "draft_action": draft_action,
                                                          "deterministic_language": script_language(request.text),
                                                          "conversation_memory": memory.model_context(session, conversation)})
                        except ValueError:
                            from backend.rules import classify
                            result = classify(request.text, draft_action)
                            # Provider failures and quota rejections have unknown billing.
                            result.usage = {"provider": "unavailable", "estimated_inr": None}
                            trace("provider", "local rules after model unavailable")
                            trace("structured_output", masked_extraction(result))
                    session.refresh(conversation)
                    if conversation.suppressed:
                        return {"messages": []}
                    # Native script takes precedence. A model can identify Romanized Hindi
                    # that the local vocabulary did not recognize.
                    if language == "en" and result.detected_language in {"hinglish", "hi"}:
                        language = "hinglish"
                    language = effective_language(session, conversation.tenant_id, conversation.brand, language)
                    action = result.intent
                    # Explicit refund/discount demands must never become an actionable
                    # return or delivery proposal through model misclassification.
                    from backend.rules import classify
                    parsed = classify(request.text, draft_action)
                    if parsed.intent == "discount_demand":
                        action = "discount_demand"
                    entities = {} if action == "discount_demand" else restore_entities(result.entities, vault)
                    if action == "reattempt" and ({"day_offset", "slot"} & entities.keys()):
                        # Ground proposed time details in this turn. Previously
                        # collected values remain in the encrypted draft.
                        for field in ("day_offset", "slot"):
                            grounded = parsed.entities.get(field) if parsed.intent == "reattempt" else None
                            if field in entities and grounded != entities[field]:
                                entities.pop(field)
                    payload = None
                    if action == "fake_attempt_claim" and conversation.reason_code in {
                        "CUSTOMER_REFUSED", "CUSTOMER_NOT_REACHABLE"
                    }:
                        conversation.suspected_fake_attempt = True
                        conversation.events = [*conversation.events, audit_event(
                            "unverified_customer_claim", claim="Rider did not call or visit")]
                        conversation.pending = None
                        conversation.state = "COLLECTING_DETAILS"
                        reply = REPLIES[language]["fake"]
                        conversation.events = [*conversation.events, {"type": "turn", "reply": reply,
                            "customer": safe, "transcript_sealed": seal({"customer": request.text, "reply": reply}),
                            "usage": result.usage,
                            "language": language, "at": datetime.now(timezone.utc).isoformat()}]
                        memory.record(session, conversation, "turn", language)
                        conversation.version = int(conversation.version or 0) + 1
                        session.commit()
                        from backend import reminders
                        reminders.cancel(identifier)
                        reminders.schedule(identifier, datetime.now(timezone.utc), conversation.reminder_sent)
                        return {"messages": [{"text": reply}]}
                    if action == "reattempt":
                        try:
                            details, payload = reattempt_details(entities, draft_details(conversation, action))
                            if not payload and details:
                                draft = details
                        except ValueError as err:
                            window_error = "sunday_unavailable" if "Sunday" in str(err) else "outside_window"
                            conversation.events = [*conversation.events, audit_event("policy_outcome",
                                rule="reattempt_window", result=window_error,
                                action="reattempt", policy_version=POLICY_VERSION)]
                    elif action == "address_update":
                        for field in ("line1", "landmark", "city"):
                            if entities.get(field) and str(entities[field]).casefold() not in request.text.casefold():
                                raise ValueError("Address must come from the customer")
                        pin = str(entities.get("pincode", ""))
                        if pin and pin not in request.text:
                            raise ValueError("Pincode must come from the customer")
                        details = {**draft_details(conversation, action), **{
                            field: entities[field] for field in ("line1", "landmark", "city", "pincode") if entities.get(field)
                        }}
                        pin = str(details.get("pincode", ""))
                        if len(pin) == 6 and pin.isdecimal():
                            pin = normalize_pincode(pin)
                            details["pincode"] = pin
                            pin_result = await client.pincode(pin)
                            trace("pincode_check", {"valid": pin_result.get("valid"),
                                                    "serviceable": pin_result.get("serviceable")})
                            if not pin_result.get("valid") or not pin_result.get("serviceable"):
                                invalid_pincode = True
                                conversation.events = [*conversation.events, audit_event("policy_outcome",
                                    rule="pincode_serviceability", result="rejected",
                                    action="address_update", policy_version=POLICY_VERSION)]
                                details.pop("pincode", None)
                                draft = details or None
                            elif details.get("line1") and details.get("landmark") and (
                                    details.get("city") or (shipment.get("address") or {}).get("city")):
                                if has_city_conflict(details, shipment, pin_result):
                                    city_conflict = True
                                    details.pop("city", None)
                                    draft = details or None
                                    conversation.events = [*conversation.events, audit_event("policy_outcome",
                                        rule="city_conflict", result="conflict",
                                        action="address_update", policy_version=POLICY_VERSION)]
                                else:
                                    payload = resolve_address(details, shipment, pin_result)
                            else:
                                draft = details
                                city_required = bool(details.get("line1") and details.get("landmark") and
                                                     not (details.get("city") or (shipment.get("address") or {}).get("city")))
                                if city_required:
                                    conversation.events = [*conversation.events, audit_event("policy_outcome",
                                        rule="city_required", result="missing",
                                        action="address_update", policy_version=POLICY_VERSION)]
                        else:
                            invalid_pincode = bool(pin)
                            if invalid_pincode:
                                conversation.events = [*conversation.events, audit_event("policy_outcome",
                                    rule="pincode_serviceability", result="invalid_format",
                                    action="address_update", policy_version=POLICY_VERSION)]
                            trace("pincode_check", {"valid": False, "serviceable": False, "source": "local_format"})
                            if details:
                                details.pop("pincode", None)
                                draft = details
                    elif action == "prepaid":
                        payload = {"mode": "prepaid"}
                    elif action == "rto":
                        payload = {"reason": "Customer confirmed return"}
                    session.refresh(conversation, attribute_names=["suppressed"])
                    if conversation.suppressed:
                        return {"messages": []}
                    if payload is not None and not action_allowed(session, conversation, action):
                        conversation.events = [*conversation.events, audit_event("policy_outcome",
                            rule="brand_policy", result="blocked", action=action, policy_version=POLICY_VERSION)]
                        payload = None
                    if payload is not None:
                        conversation.pending = {"action": action, "payload": seal(payload)}
                        conversation.state = "AWAITING_CONFIRMATION"
                        conversation.events = [*conversation.events, audit_event("action_proposed",
                            **action_summary(action, payload))]
                        label = CONFIRM_TEMPLATES.get(language, CONFIRM_TEMPLATES["en"])
                        reply = f"{label}: {json.dumps(payload, ensure_ascii=False)}"
                    else:
                        conversation.pending = ({"draft_action": action, "draft": seal(draft)}
                            if draft and action_allowed(session, conversation, action) else None)
                        conversation.state = "CLOSED_POLITELY" if action == "abuse" else "COLLECTING_DETAILS"
                        reply = (REPLIES[language]["pincode_invalid"] if invalid_pincode else
                                 REPLIES[language]["city_conflict"] if city_conflict else
                                 REPLIES[language]["city_required"] if city_required else
                                 REPLIES[language][window_error] if window_error else
                                 POLICY_REPLIES[language].get(action, REPLIES[language]["clarify"]))
                except (ValueError, KeyError, TypeError):
                    conversation.pending = None
                    reply = REPLIES[language]["details"]
            masked_customer, _ = private_prompt(request.text)
            audit_reply = (reply.split(": {", 1)[0] if conversation.state == "AWAITING_CONFIRMATION"
                           else REPLIES[previous_language]["recorded"]
                           if outcome and outcome.startswith("SUCCEEDED") and action == "prepaid"
                           else reply)
            conversation.events = [*conversation.events, {"type": "turn", "state": conversation.state,
                                                           "customer": masked_customer, "reply": audit_reply,
                                                           "transcript_sealed": seal({"customer": request.text, "reply": reply}),
                                                           "at": datetime.now(timezone.utc).isoformat(),
                                                           "language": language,
                                                           "usage": result.usage if result is not None else {}}]
            pending = conversation.pending or {}
            memory_action = pending.get("action") or pending.get("draft_action")
            memory_details = {}
            if pending.get("payload") or pending.get("draft"):
                memory_details = unseal(pending.get("payload") or pending["draft"])
            elif outcome is not None:
                memory_action = action
                memory_details = payload
            memory.record(session, conversation, "confirmation" if outcome is not None else "turn",
                          language, memory_action, memory_details, outcome)
            conversation.version = int(conversation.version or 0) + 1
            session.commit()
            from backend import reminders
            reminders.cancel(identifier)
            if conversation.state in reminders.WAIT_STATES and not conversation.suppressed:
                reminders.schedule(identifier, datetime.now(timezone.utc), conversation.reminder_sent)
            return {"messages": [{"text": reply}]}
        finally:
            await client.close()
