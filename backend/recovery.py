"""Reconcile persisted operations after a process interruption."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import httpx
from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy import select

from backend.config import get_settings
from backend.store import Conversation, Outbox, Session
from backend.tms import TMSClient, WriteDiscrepancy, effect_landed, reconcile_write, retry_after_seconds
from backend.clock import today_ist
from backend.policy import action_allowed

workers = {}
active = False


def schedule(key, delay=30):
    if not active or key in workers:
        return
    task = asyncio.create_task(run_scheduled(key, delay))
    workers[key] = task
    task.add_done_callback(lambda finished: workers.pop(key, None))


async def run_scheduled(key, delay):
    from backend.eval_api import conversation_locks, shipment_locks
    for attempt in range(3):
        await asyncio.sleep(delay if attempt == 0 else max(delay, 30) * 2 ** (attempt - 1))
        with Session() as session:
            row = session.get(Outbox, key)
            if not row or row.status not in {"PENDING", "IN_FLIGHT"}:
                return
            due = row.next_attempt_at
            if due and due.tzinfo is None:
                due = due.replace(tzinfo=timezone.utc)
            conversation = session.get(Conversation, row.conversation_id)
            if not conversation:
                return
            identifier, scope = conversation.id, (conversation.tenant_id, conversation.awb)
        if due:
            await asyncio.sleep(max(0, (due - datetime.now(timezone.utc)).total_seconds()))
        async with conversation_locks[identifier]:
            async with shipment_locks[scope]:
                outcome = await recover_one(key)
        if outcome != "failed":
            return
        with Session() as session:
            row = session.get(Outbox, key)
            if not row or row.status == "DEAD_LETTER":
                return


def resume():
    global active
    active = True
    with Session.begin() as session:
        # Repair records written by earlier versions that committed success
        # before updating the conversation.
        completed = select(Outbox.conversation_id).where(
            Outbox.status.in_(["SUCCEEDED", "SUCCEEDED_RECONCILED"]), Outbox.action != "opt_out")
        for conversation in session.scalars(select(Conversation).where(
                Conversation.state == "WRITING_TO_TMS", Conversation.suppressed.is_(False),
                Conversation.id.in_(completed))):
            conversation.state = "RESOLVED"
            conversation.pending = None
            conversation.events = [*conversation.events, {"type": "recovery", "state": "RESOLVED",
                "at": datetime.now(timezone.utc).isoformat()}]
        keys = list(session.scalars(select(Outbox.key).where(Outbox.status.in_(["PENDING", "IN_FLIGHT"]))))
    for key in keys:
        schedule(key, 0)


async def stop():
    global active
    active = False
    pending = list(workers.values())
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)


async def recover_pending(tenant_id=None):
    from backend.eval_api import conversation_locks, shipment_locks

    with Session() as session:
        query = select(Outbox.key, Outbox.conversation_id, Conversation.tenant_id, Conversation.awb).join(
            Conversation, Outbox.conversation_id == Conversation.id).where(Outbox.status.in_(["PENDING", "IN_FLIGHT"]))
        if tenant_id is not None:
            query = query.where(Conversation.tenant_id == tenant_id)
        items = list(session.execute(query))
    results = {"recovered": 0, "failed": 0}
    for key, identifier, tenant, awb in items:
        async with conversation_locks[identifier]:
            async with shipment_locks[(tenant, awb)]:
                outcome = await recover_one(key)
        if outcome:
            results[outcome] += 1
    return results


async def recover_one(key):
    from backend.eval_api import WriteSuppressed, cipher, limiter, unseal

    with Session() as session:
        item = session.get(Outbox, key)
        if not item or item.status not in {"PENDING", "IN_FLIGHT"}:
            return None
        due = item.next_attempt_at
        if due and due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        if due and due > datetime.now(timezone.utc):
            return None
        conversation = session.get(Conversation, item.conversation_id)
        if not conversation:
            item.status = "DEAD_LETTER"
            session.commit()
            return "failed"
        try:
            credential = cipher().decrypt(conversation.credential.encode()).decode()
            payload = unseal(item.payload) if "encrypted" in item.payload else item.payload
        except (InvalidToken, ValueError, HTTPException):
            item.status = "DEAD_LETTER"
            session.commit()
            return "failed"
        client = TMSClient(get_settings().tms_base_url, credential, limiter)
        try:
            shipment = await client.shipment(conversation.awb)
            if effect_landed(shipment, item.action, payload):
                item.status = "SUCCEEDED_RECONCILED"
            else:
                if (conversation.suppressed or conversation.state == "HUMAN_TAKEOVER") and item.action != "opt_out":
                    item.status = "CANCELLED"
                    item.next_attempt_at = None
                    session.commit()
                    return "failed"
                if item.action == "reattempt" and (shipment.get("status") == "REATTEMPT_SCHEDULED" or shipment.get("next_attempt")):
                    raise WriteDiscrepancy(item.action, payload, shipment)
                valid_date = True
                if item.action == "reattempt":
                    try:
                        target = date.fromisoformat(payload["date"])
                        valid_date = 0 <= (target - today_ist()).days <= 3 and target.weekday() != 6
                    except (KeyError, ValueError):
                        valid_date = False
                if not valid_date or not action_allowed(session, conversation, item.action):
                    item.status = "DEAD_LETTER"
                    session.commit()
                    return "failed"
                item.status = "IN_FLIGHT"
                session.commit()
                if item.attempts >= 4:
                    item.status = "DEAD_LETTER"
                    session.commit()
                    return "failed"
                def record_attempt():
                    if item.action != "opt_out":
                        session.refresh(conversation, attribute_names=["suppressed", "state"])
                        if conversation.suppressed or conversation.state == "HUMAN_TAKEOVER":
                            raise WriteSuppressed()
                    item.attempts += 1
                    session.commit()
                item.status = await reconcile_write(client, conversation.awb, item.action, payload, key,
                                                    record_attempt, item.attempts)
            if item.action != "opt_out" and not conversation.suppressed and conversation.state != "HUMAN_TAKEOVER":
                conversation.state = "RESOLVED"
                conversation.pending = None
                conversation.events = [*conversation.events, {"type": "recovery", "state": "RESOLVED",
                    "at": datetime.now(timezone.utc).isoformat()}]
            elif item.action != "opt_out":
                conversation.events = [*conversation.events, {"type": "recovery_observed", "action": item.action,
                    "at": datetime.now(timezone.utc).isoformat()}]
            item.next_attempt_at = None
            session.commit()
            return "recovered"
        except WriteSuppressed:
            # A STOP can be persisted while a retry is waiting. Read again on
            # recovery before cancelling a potentially landed operation.
            item.status = "PENDING"
            item.next_attempt_at = None
            session.commit()
            schedule(key, 0)
            return "failed"
        except WriteDiscrepancy as error:
            item.status = "NEEDS_REVIEW"
            item.next_attempt_at = None
            if not conversation.suppressed:
                conversation.state = "HUMAN_TAKEOVER"
            conversation.pending = None
            conversation.events = [*conversation.events, {"type": "write_discrepancy", **error.evidence,
                "at": datetime.now(timezone.utc).isoformat()}]
            session.commit()
            return "failed"
        except httpx.HTTPError as error:
            permanent = isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500 and error.response.status_code != 429
            item.status = "DEAD_LETTER" if permanent else "PENDING"
            delay = max(30, retry_after_seconds(error.response)) if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 429 else 30
            item.next_attempt_at = None if permanent else datetime.now(timezone.utc) + timedelta(seconds=delay)
            session.commit()
            return "failed"
        finally:
            await client.close()
