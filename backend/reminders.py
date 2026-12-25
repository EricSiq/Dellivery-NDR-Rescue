"""Wake only for due conversations. Suspended hosts resume overdue work on startup."""
import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from backend.store import Conversation, Session

tasks = {}
active = False
REMINDER_TEXT = {
    "en": "Would you like help with your delivery?",
    "hinglish": "Kya aapko delivery mein madad chahiye?",
    "hi": "क्या आपको डिलीवरी में मदद चाहिए?",
    "ta": "உங்கள் டெலிவரிக்கு உதவி வேண்டுமா?",
}


def advance(now=None, tenant=None, identifier=None, sessions=Session):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    reminded = handed_off = 0
    with sessions.begin() as session:
        query = select(Conversation).where(Conversation.state == "AWAITING_CUSTOMER")
        if tenant is not None:
            query = query.where(Conversation.tenant_id == tenant)
        if identifier is not None:
            query = query.where(Conversation.id == identifier)
        for row in session.scalars(query):
            created = row.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            age = now - created
            if row.suppressed:
                continue
            if age >= timedelta(minutes=15) and not row.reminder_sent:
                row.reminder_sent = True
                language = next((e["language"] for e in reversed(row.events) if "language" in e), "en")
                row.events = [*row.events, {"type": "reminder", "text": REMINDER_TEXT.get(language, REMINDER_TEXT["en"]),
                                            "at": now.isoformat()}]
                reminded += 1
            elif age >= timedelta(minutes=30) and row.reminder_sent:
                row.state = "HUMAN_TAKEOVER"
                row.events = [*row.events, {"type": "silence_handoff", "at": now.isoformat()}]
                handed_off += 1
    return {"reminded": reminded, "handed_off": handed_off}


async def wait_for_due(identifier, created, reminded):
    from backend.eval_api import conversation_locks
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    for minutes in ((30,) if reminded else (15, 30)):
        delay = (created + timedelta(minutes=minutes) - datetime.now(timezone.utc)).total_seconds()
        await asyncio.sleep(max(0, delay))
        async with conversation_locks[identifier]:
            advance(identifier=identifier)


def schedule(identifier, created, reminded=False):
    if not active or identifier in tasks:
        return
    task = asyncio.create_task(wait_for_due(identifier, created, reminded))
    tasks[identifier] = task
    task.add_done_callback(lambda finished: tasks.pop(identifier, None) if tasks.get(identifier) is finished else None)


def cancel(identifier):
    task = tasks.pop(identifier, None)
    if task is not None:
        task.cancel()


def resume():
    global active
    active = True
    with Session() as session:
        rows = [(r.id, r.created_at, r.reminder_sent) for r in session.scalars(select(Conversation).where(
            Conversation.state == "AWAITING_CUSTOMER", Conversation.suppressed.is_(False)))]
    for identifier, created, reminded in rows:
        schedule(identifier, created, reminded)


async def stop():
    global active
    active = False
    pending = list(tasks.values())
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
