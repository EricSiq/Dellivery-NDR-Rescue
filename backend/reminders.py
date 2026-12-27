"""Wake only for due conversations. Suspended hosts resume overdue work on startup."""
import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from backend.config import get_settings
from backend.store import Conversation, Session
from backend.policy import effective_language

tasks = {}
active = False
REMINDER_TEXT = {
    "en": "Would you like help with your delivery?",
    "hinglish": "Kya aapko delivery mein madad chahiye?",
    "hi": "क्या आपको डिलीवरी में मदद चाहिए?",
    "ta": "உங்கள் டெலிவரிக்கு உதவி வேண்டுமா?",
}


WAIT_STATES = ("AWAITING_CUSTOMER", "COLLECTING_DETAILS", "AWAITING_CONFIRMATION")


def _aware(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def idle_since(row):
    """Latest non-reminder activity timestamp, falling back to created_at."""
    latest = _aware(row.created_at)
    for event in row.events or ():
        if event.get("type") in {"reminder", "silence_handoff"} or not event.get("at"):
            continue
        try:
            ts = _aware(datetime.fromisoformat(event["at"]))
            if ts > latest:
                latest = ts
        except (ValueError, TypeError):
            pass
    return latest


def advance(now=None, tenant=None, identifier=None, sessions=Session):
    now = _aware(now or datetime.now(timezone.utc))
    reminded = handed_off = 0
    outbound_on = get_settings().outbound_messaging_enabled
    with sessions.begin() as session:
        query = select(Conversation).where(Conversation.state.in_(WAIT_STATES))
        if tenant is not None:
            query = query.where(Conversation.tenant_id == tenant)
        if identifier is not None:
            query = query.where(Conversation.id == identifier)
        for row in session.scalars(query):
            age = now - idle_since(row)
            if row.suppressed:
                continue
            version = int(row.version or 0)
            if age >= timedelta(minutes=15) and not row.reminder_sent:
                language = next((e["language"] for e in reversed(row.events) if "language" in e), "en")
                language = effective_language(session, row.tenant_id, row.brand, language)
                text = REMINDER_TEXT.get(language, REMINDER_TEXT["en"])
                res = session.execute(
                    update(Conversation)
                    .where(
                        Conversation.id == row.id,
                        Conversation.version == version,
                        Conversation.suppressed.is_(False),
                        Conversation.reminder_sent.is_(False),
                        Conversation.state.in_(WAIT_STATES),
                    )
                    .values(
                        reminder_sent=True,
                        version=version + 1,
                        events=[*row.events, {"type": "reminder", "text": text, "at": now.isoformat()}],
                    ),
                    execution_options={"synchronize_session": False},
                )
                if (res.rowcount or 0) == 1:
                    reminded += 1
                    if outbound_on:
                        from backend.messaging import enqueue_outbound_in_session
                        try:
                            enqueue_outbound_in_session(
                                session,
                                tenant_id=row.tenant_id,
                                conversation_id=row.id,
                                channel="whatsapp",
                                kind="reminder",
                                template_name="ndr_reminder",
                                body=text,
                                idempotency_key=f"reminder:{row.id}",
                                now=now,
                            )
                        except (LookupError, PermissionError, ValueError):
                            pass
            elif age >= timedelta(minutes=30) and row.reminder_sent:
                handoff_events = [*row.events, {"type": "silence_handoff", "at": now.isoformat()}]
                voice_enabled = get_settings().outbound_voice_enabled
                if voice_enabled:
                    from backend.voice import enqueue_voice_followup_in_session, is_quiet_hours_ist
                    settings = get_settings()
                    if is_quiet_hours_ist(now, settings.quiet_hours_start_ist, settings.quiet_hours_end_ist):
                        handoff_events.append({
                            "type": "voice_deferred_quiet_hours",
                            "at": now.isoformat(),
                            "rule": "quiet_hours_ist",
                        })
                    else:
                        handoff_events.append({
                            "type": "voice_call_queued",
                            "at": now.isoformat(),
                            "operation": f"voice:{row.id}",
                            "provider": settings.voice_provider,
                            "status": "queued",
                        })
                res = session.execute(
                    update(Conversation)
                    .where(
                        Conversation.id == row.id,
                        Conversation.version == version,
                        Conversation.suppressed.is_(False),
                        Conversation.reminder_sent.is_(True),
                        Conversation.state.in_(WAIT_STATES),
                    )
                    .values(
                        state="HUMAN_TAKEOVER",
                        version=version + 1,
                        events=handoff_events,
                    ),
                    execution_options={"synchronize_session": False},
                )
                if (res.rowcount or 0) == 1:
                    handed_off += 1
                    if voice_enabled:
                        enqueue_voice_followup_in_session(session, row, now=now)
    return {"reminded": reminded, "handed_off": handed_off}


async def wait_for_due(identifier, created, reminded):
    from backend.eval_api import conversation_locks
    created = _aware(created)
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
        rows = [(r.id, idle_since(r), r.reminder_sent) for r in session.scalars(select(Conversation).where(
            Conversation.state.in_(WAIT_STATES), Conversation.suppressed.is_(False)))]
    for identifier, since, reminded in rows:
        schedule(identifier, since, reminded)


async def stop():
    global active
    active = False
    pending = list(tasks.values())
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
