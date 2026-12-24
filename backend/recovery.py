"""Reconcile persisted operations after a process interruption."""
import asyncio
from datetime import date

import httpx
from cryptography.fernet import InvalidToken
from sqlalchemy import select

from backend.config import get_settings
from backend.store import Conversation, Outbox, Session
from backend.tms import TMSClient, effect_landed, reconcile_write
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
            conversation = session.get(Conversation, row.conversation_id)
            if not conversation:
                return
            identifier, scope = conversation.id, (conversation.tenant_id, conversation.awb)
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
    with Session() as session:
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
    from backend.eval_api import cipher, limiter, unseal

    with Session() as session:
        item = session.get(Outbox, key)
        if not item or item.status not in {"PENDING", "IN_FLIGHT"}:
            return None
        conversation = session.get(Conversation, item.conversation_id)
        if not conversation or (conversation.suppressed and item.action != "opt_out"):
            item.status = "DEAD_LETTER"
            session.commit()
            return "failed"
        try:
            credential = cipher().decrypt(conversation.credential.encode()).decode()
            payload = unseal(item.payload) if "encrypted" in item.payload else item.payload
        except (InvalidToken, ValueError):
            item.status = "DEAD_LETTER"
            session.commit()
            return "failed"
        client = TMSClient(get_settings().tms_base_url, credential, limiter)
        try:
            shipment = await client.shipment(conversation.awb)
            if effect_landed(shipment, item.action, payload):
                item.status = "SUCCEEDED_RECONCILED"
            else:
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
                    item.attempts += 1
                    session.commit()
                item.status = await reconcile_write(client, conversation.awb, item.action, payload, key,
                                                    record_attempt, item.attempts)
            if item.action != "opt_out":
                conversation.state = "RESOLVED"
                conversation.pending = None
            session.commit()
            return "recovered"
        except httpx.HTTPError as error:
            permanent = isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500 and error.response.status_code != 429
            item.status = "DEAD_LETTER" if permanent else "PENDING"
            session.commit()
            return "failed"
        finally:
            await client.close()
