"""Conversation-scoped, data-minimized workflow memory."""
import uuid
import asyncio
import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, select

from backend.config import get_settings
from backend.store import ConversationMemory, Session

STATES = {"QUEUED", "AWAITING_CUSTOMER", "COLLECTING_DETAILS", "AWAITING_CONFIRMATION",
          "WRITING_TO_TMS", "RESOLVED", "HUMAN_TAKEOVER", "OPTED_OUT", "CLOSED_POLITELY"}
ACTIONS = {"reattempt", "address_update", "prepaid", "rto", "opt_out"}
LANGUAGES = {"en", "hinglish", "hi", "ta"}
SLOTS = {"morning", "afternoon", "evening"}
ADDRESS_FIELDS = ("line1", "landmark", "city", "pincode")
WRITE_STATUSES = {"SUCCEEDED", "SUCCEEDED_RECONCILED", "NEEDS_REVIEW"}
MAX_ENTRIES = 100
cleanup_task = None
logger = logging.getLogger(__name__)


def cutoff(now=None):
    now = now or datetime.now(timezone.utc)
    return now - timedelta(days=max(1, get_settings().memory_retention_days))


def clean_facts(state, language, action=None, details=None, write_status=None, suspected_claim=False):
    """Construct fields from closed vocabularies. Never accept free-form text."""
    facts = {"state": state if isinstance(state, str) and state in STATES else "COLLECTING_DETAILS",
             "language": language if isinstance(language, str) and language in LANGUAGES else "en"}
    if isinstance(action, str) and action in ACTIONS:
        facts["action"] = action
    if isinstance(write_status, str) and write_status in WRITE_STATUSES:
        facts["write_status"] = write_status
    if suspected_claim is True:
        facts["unverified_rider_claim"] = True
    details = details if isinstance(details, dict) else {}
    if action == "reattempt":
        if isinstance(details.get("slot"), str) and details["slot"] in SLOTS:
            facts["slot"] = details["slot"]
        raw_date = details.get("date")
        if isinstance(raw_date, str):
            try:
                if date.fromisoformat(raw_date).isoformat() == raw_date:
                    facts["date"] = raw_date
            except ValueError:
                pass
    elif action == "address_update":
        facts["address_fields_present"] = [field for field in ADDRESS_FIELDS if details.get(field)]
    return facts


def record(session, conversation, source, language, action=None, details=None, write_status=None):
    if source not in {"turn", "confirmation", "stop"}:
        raise ValueError("Invalid memory source")
    if not get_settings().memory_enabled:
        return
    session.execute(delete(ConversationMemory).where(
        ConversationMemory.tenant_id == conversation.tenant_id,
        ConversationMemory.conversation_id == conversation.id,
        ConversationMemory.created_at < cutoff()))
    session.add(ConversationMemory(id=str(uuid.uuid4()), tenant_id=conversation.tenant_id,
        conversation_id=conversation.id, source=source,
        facts=clean_facts(conversation.state, language, action, details, write_status,
                          conversation.suspected_fake_attempt)))
    session.flush()
    excess = select(ConversationMemory.id).where(
        ConversationMemory.tenant_id == conversation.tenant_id,
        ConversationMemory.conversation_id == conversation.id).order_by(
            ConversationMemory.created_at.desc(), ConversationMemory.id.desc()).offset(MAX_ENTRIES)
    session.execute(delete(ConversationMemory).where(ConversationMemory.id.in_(excess)))


def entries(session, conversation, now=None, limit=MAX_ENTRIES):
    query = select(ConversationMemory).where(
        ConversationMemory.tenant_id == conversation.tenant_id,
        ConversationMemory.conversation_id == conversation.id,
        ConversationMemory.created_at >= cutoff(now)).order_by(
            ConversationMemory.created_at.desc(), ConversationMemory.id.desc()).limit(max(1, min(limit, MAX_ENTRIES)))
    return [{"source": row.source if row.source in {"turn", "confirmation", "stop"} else "turn",
             "created_at": row.created_at.isoformat(), "facts": project(row.facts)}
            for row in session.scalars(query)]


def project(facts):
    # Revalidate stored data before it is used in a prompt.
    data = facts if isinstance(facts, dict) else {}
    fields = data.get("address_fields_present")
    details = {"date": data.get("date"), "slot": data.get("slot")}
    if isinstance(fields, list):
        details.update({field: True for field in ADDRESS_FIELDS if field in fields})
    return clean_facts(data.get("state"), data.get("language"), data.get("action"), details,
                       data.get("write_status"), data.get("unverified_rider_claim"))


def latest(session, conversation, now=None):
    if not get_settings().memory_enabled:
        return {}
    rows = entries(session, conversation, now, 1)
    return rows[0]["facts"] if rows else {}


def model_context(session, conversation):
    if not get_settings().memory_enabled:
        return {}
    rows = entries(session, conversation, limit=1)
    if not rows:
        return {}
    return {"facts": rows[0]["facts"], "source": rows[0]["source"],
            "recorded_at": rows[0]["created_at"]}


def prune(session, now=None):
    return session.execute(delete(ConversationMemory).where(
        ConversationMemory.created_at < cutoff(now))).rowcount


def remove(session, tenant_id, conversation_id):
    return session.execute(delete(ConversationMemory).where(
        ConversationMemory.tenant_id == tenant_id, ConversationMemory.conversation_id == conversation_id)).rowcount


async def cleanup_expired():
    while True:
        await asyncio.sleep(3600)
        try:
            with Session.begin() as session:
                prune(session)
        except Exception as error:
            logger.warning("Memory cleanup failed (%s)", type(error).__name__)


def start_cleanup():
    global cleanup_task
    if cleanup_task is None or cleanup_task.done():
        cleanup_task = asyncio.create_task(cleanup_expired())


async def stop_cleanup():
    global cleanup_task
    if cleanup_task is not None:
        cleanup_task.cancel()
        await asyncio.gather(cleanup_task, return_exceptions=True)
        cleanup_task = None
