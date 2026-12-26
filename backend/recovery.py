"""Reconcile persisted operations after a process interruption."""
import asyncio
from datetime import date, datetime, timedelta, timezone

import httpx
from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy import select

from backend.config import get_settings
from backend.store import Conversation, Outbox, Session
from backend.tms import TMSClient, WriteDiscrepancy, state_matches, effect_landed, reconcile_write, retry_after_seconds
from backend.clock import today_ist
from backend.policy import action_allowed

workers = {}
active = False
_recovery_worker_id = None


def schedule(key, delay=30):
    if not active or key in workers:
        return
    task = asyncio.create_task(run_scheduled(key, delay))
    workers[key] = task
    task.add_done_callback(lambda finished: workers.pop(key, None))


async def run_scheduled(key, delay):
    for attempt in range(3):
        await asyncio.sleep(delay if attempt == 0 else max(delay, 30) * 2 ** (attempt - 1))
        with Session() as session:
            row = session.get(Outbox, key)
            if not row or row.status not in {"PENDING", "IN_FLIGHT"}:
                return
            due = row.next_attempt_at
            if due and due.tzinfo is None:
                due = due.replace(tzinfo=timezone.utc)
        if due:
            await asyncio.sleep(max(0, (due - datetime.now(timezone.utc)).total_seconds()))
        outcome = await recover_one(key)
        if outcome not in {"failed", "stale_lease"}:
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
    global _recovery_worker_id
    from backend.coordination import claim_outbox_batch, default_worker_id, record_heartbeat
    if _recovery_worker_id is None:
        _recovery_worker_id = default_worker_id("recover")
    worker_id = _recovery_worker_id
    claimed = claim_outbox_batch(Session, worker_id, tenant_id=tenant_id, limit=50)
    results = {"recovered": 0, "failed": 0, "stale_lease": 0}
    for key, token in claimed:
        outcome = await recover_one_fenced(key, worker_id, token, sessions=Session)
        if outcome:
            results[outcome] = results.get(outcome, 0) + 1
    record_heartbeat(Session, worker_id, "recovery", "ok", results)
    if (get_settings().coordinator_mode or "local").strip().lower() != "database" and results["stale_lease"] == 0:
        results.pop("stale_lease", None)
    return results


class LeaseLostError(Exception):
    """Raised when a worker loses its outbox lease before completing an attempt."""


async def recover_one_fenced(key, worker_id, fencing_token, sessions=None, client_factory=None):
    """Recover an already-claimed outbox item without holding a DB transaction across HTTP calls."""
    from backend.coordination import complete_outbox_and_update_conversation, complete_outbox_fenced, increment_outbox_attempt_fenced
    from backend.eval_api import WriteSuppressed, cipher, get_limiter, unseal

    sessions = sessions or Session
    with sessions() as session:
        item = session.get(Outbox, key)
        if not item:
            return None
        action = item.action
        attempts_used = int(item.attempts or 0)
        pre_timeline_count = item.pre_timeline_count
        conversation_id = item.conversation_id
        raw_payload = item.payload
        conversation = session.get(Conversation, conversation_id)
        if not conversation:
            ok = complete_outbox_fenced(sessions, key, worker_id, fencing_token, "DEAD_LETTER",
                                        last_error_class="missing_conversation")
            return "failed" if ok else "stale_lease"
        awb = conversation.awb
        suppressed = bool(conversation.suppressed)
        state = conversation.state
        encrypted_cred = conversation.credential
        policy_ok = action_allowed(session, conversation, action)

    try:
        credential = cipher().decrypt(encrypted_cred.encode()).decode()
        payload = unseal(raw_payload) if isinstance(raw_payload, dict) and "encrypted" in raw_payload else raw_payload
    except (InvalidToken, ValueError, HTTPException) as error:
        ok = complete_outbox_fenced(sessions, key, worker_id, fencing_token, "DEAD_LETTER",
                                    last_error_class=type(error).__name__)
        return "failed" if ok else "stale_lease"

    client = client_factory(credential) if client_factory else TMSClient(
        get_settings().tms_base_url, credential, get_limiter()
    )
    try:
        shipment = await client.shipment(awb)
        if effect_landed(shipment, action, payload, key=key, pre_timeline_count=pre_timeline_count):
            new_status = "SUCCEEDED_RECONCILED"
        else:
            if state_matches(shipment, action, payload):
                raise WriteDiscrepancy(action, payload, shipment)
            with sessions() as session:
                conv = session.get(Conversation, conversation_id)
                suppressed = bool(conv.suppressed) if conv else True
                state = conv.state if conv else "OPTED_OUT"
                policy_ok = action_allowed(session, conv, action) if conv else False
            if (suppressed or state == "HUMAN_TAKEOVER") and action != "opt_out":
                ok = complete_outbox_fenced(sessions, key, worker_id, fencing_token, "CANCELLED",
                                            last_error_class="suppressed_or_takeover")
                return "failed" if ok else "stale_lease"
            if action == "reattempt" and (shipment.get("status") == "REATTEMPT_SCHEDULED" or shipment.get("next_attempt")):
                raise WriteDiscrepancy(action, payload, shipment)
            valid_date = True
            if action == "reattempt":
                try:
                    target = date.fromisoformat(payload["date"])
                    valid_date = 0 <= (target - today_ist()).days <= 3 and target.weekday() != 6
                except (KeyError, ValueError):
                    valid_date = False
            if not valid_date or not policy_ok or attempts_used >= 4:
                err = "invalid_date" if not valid_date else ("policy_blocked" if not policy_ok else "attempts_exhausted")
                ok = complete_outbox_fenced(sessions, key, worker_id, fencing_token, "DEAD_LETTER",
                                            last_error_class=err)
                return "failed" if ok else "stale_lease"

            if pre_timeline_count is None and isinstance(shipment.get("timeline"), list):
                pre_timeline_count = len(shipment["timeline"])
                with sessions.begin() as session:
                    outbox_row = session.get(Outbox, key)
                    if outbox_row and outbox_row.lease_owner == worker_id and outbox_row.fencing_token == fencing_token:
                        outbox_row.pre_timeline_count = pre_timeline_count

            def record_attempt():
                if action != "opt_out":
                    with sessions() as check_session:
                        conv = check_session.get(Conversation, conversation_id)
                        if not conv or conv.suppressed or conv.state == "HUMAN_TAKEOVER":
                            raise WriteSuppressed()
                if not increment_outbox_attempt_fenced(sessions, key, worker_id, fencing_token):
                    raise LeaseLostError()

            new_status = await reconcile_write(
                client, awb, action, payload, key, record_attempt, attempts_used,
                pre_timeline_count=pre_timeline_count,
            )

        # Single atomic DB transaction updates BOTH outbox status and conversation state under fencing token.
        def _apply_recovered(conv):
            if action != "opt_out" and not conv.suppressed and conv.state != "HUMAN_TAKEOVER":
                conv.state = "RESOLVED"
                conv.pending = None
                conv.events = [*conv.events, {"type": "recovery", "state": "RESOLVED",
                    "at": datetime.now(timezone.utc).isoformat()}]
            elif action != "opt_out":
                conv.events = [*conv.events, {"type": "recovery_observed", "action": action,
                    "at": datetime.now(timezone.utc).isoformat()}]

        if not complete_outbox_and_update_conversation(
            sessions, key, worker_id, fencing_token, new_status,
            conversation_id=conversation_id, conv_updater=_apply_recovered,
        ):
            return "stale_lease"
        return "recovered"
    except WriteSuppressed:
        ok = complete_outbox_fenced(sessions, key, worker_id, fencing_token, "PENDING",
                                    last_error_class="WriteSuppressed")
        if ok:
            schedule(key, 0)
        return "failed" if ok else "stale_lease"
    except WriteDiscrepancy as error:
        evidence = dict(error.evidence)

        def _apply_discrepancy(conv):
            if not conv.suppressed:
                conv.state = "HUMAN_TAKEOVER"
            conv.pending = None
            conv.events = [*conv.events, {"type": "write_discrepancy", **evidence,
                "at": datetime.now(timezone.utc).isoformat()}]

        if not complete_outbox_and_update_conversation(
            sessions, key, worker_id, fencing_token, "NEEDS_REVIEW",
            conversation_id=conversation_id, conv_updater=_apply_discrepancy,
            last_error_class="WriteDiscrepancy",
        ):
            return "stale_lease"
        return "failed"
    except LeaseLostError:
        return "stale_lease"
    except RuntimeError:
        ok = complete_outbox_fenced(sessions, key, worker_id, fencing_token, "DEAD_LETTER",
                                    last_error_class="attempts_exhausted")
        return "failed" if ok else "stale_lease"
    except httpx.HTTPError as error:
        permanent = isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500 and error.response.status_code != 429
        delay = max(30, retry_after_seconds(error.response)) if isinstance(error, httpx.HTTPStatusError) and error.response.status_code == 429 else 30
        next_due = None if permanent else datetime.now(timezone.utc) + timedelta(seconds=delay)
        ok = complete_outbox_fenced(
            sessions, key, worker_id, fencing_token,
            "DEAD_LETTER" if permanent else "PENDING",
            next_attempt_at=next_due,
            last_error_class=type(error).__name__,
        )
        return "failed" if ok else "stale_lease"
    finally:
        await client.close()


async def recover_one(key):
    """Claim `key` with a lease and fencing token, then run fenced recovery."""
    from backend.coordination import claim_outbox, default_worker_id

    worker_id = default_worker_id("recover-one")
    token = claim_outbox(Session, key, worker_id)
    if token is None:
        return None
    return await recover_one_fenced(key, worker_id, token, sessions=Session)
