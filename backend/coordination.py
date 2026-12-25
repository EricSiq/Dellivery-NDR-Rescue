"""PostgreSQL-backed (with SQLite fallback) distributed coordination primitives."""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import os
import socket
import time
import uuid

import httpx
from sqlalchemy import and_, delete, or_, select, text, update
from sqlalchemy.exc import IntegrityError

from backend.store import Conversation, Outbox, SyncCheckpoint, TmsRateEvent, WorkerHeartbeat


def default_worker_id(prefix: str = "worker") -> str:
    return f"{prefix}-{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def is_postgres(session) -> bool:
    bind = session.get_bind()
    return bind is not None and bind.dialect.name == "postgresql"


def _advisory_lock_id(scope: str) -> int:
    digest = hashlib.sha256(scope.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def lock_shipment_xact(session, tenant_id: str, awb: str) -> None:
    """Serialize mutations for (tenant_id, awb) inside the current PG transaction."""
    if is_postgres(session):
        lock_id = _advisory_lock_id(f"shipment:{tenant_id}:{awb}")
        session.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": lock_id})


def transition_conversation_cas(session, conversation_id: str, expected_version: int, **values) -> bool:
    """Optimistic compare-and-swap transition on conversations.version."""
    result = session.execute(
        update(Conversation)
        .where(Conversation.id == conversation_id, Conversation.version == expected_version)
        .values(version=expected_version + 1, **values),
        execution_options={"synchronize_session": False},
    )
    return (result.rowcount or 0) == 1


def claim_outbox(sessions, key: str, worker_id: str, lease_seconds: int = 60, now: datetime | None = None) -> int | None:
    """Atomically claim a single due outbox item, returning its new fencing token."""
    now = _aware(now or datetime.now(timezone.utc))
    expires_at = now + timedelta(seconds=max(1, lease_seconds))
    eligible = and_(
        Outbox.key == key,
        Outbox.status.in_(["PENDING", "IN_FLIGHT"]),
        or_(Outbox.next_attempt_at.is_(None), Outbox.next_attempt_at <= now),
        or_(Outbox.lease_expires_at.is_(None), Outbox.lease_expires_at <= now),
    )
    with sessions.begin() as session:
        if is_postgres(session):
            row = session.scalars(select(Outbox).where(eligible).with_for_update(skip_locked=True)).first()
            if row is None:
                return None
            new_token = int(row.fencing_token or 0) + 1
            row.status = "IN_FLIGHT"
            row.lease_owner = worker_id
            row.lease_expires_at = expires_at
            row.fencing_token = new_token
            return new_token
        result = session.execute(
            update(Outbox)
            .where(eligible)
            .values(
                status="IN_FLIGHT",
                lease_owner=worker_id,
                lease_expires_at=expires_at,
                fencing_token=Outbox.fencing_token + 1,
            ),
            execution_options={"synchronize_session": False},
        )
        if (result.rowcount or 0) != 1:
            return None
        row = session.get(Outbox, key)
        return int(row.fencing_token) if row is not None else None


def claim_outbox_batch(
    sessions,
    worker_id: str,
    tenant_id: str | None = None,
    limit: int = 10,
    lease_seconds: int = 60,
    now: datetime | None = None,
) -> list[tuple[str, int]]:
    """Claim up to `limit` due outbox items across workers without double-claiming."""
    now = _aware(now or datetime.now(timezone.utc))
    expires_at = now + timedelta(seconds=max(1, lease_seconds))
    eligible = and_(
        Outbox.status.in_(["PENDING", "IN_FLIGHT"]),
        or_(Outbox.next_attempt_at.is_(None), Outbox.next_attempt_at <= now),
        or_(Outbox.lease_expires_at.is_(None), Outbox.lease_expires_at <= now),
    )
    claimed: list[tuple[str, int]] = []
    with sessions.begin() as session:
        query = select(Outbox).join(Conversation, Outbox.conversation_id == Conversation.id).where(eligible)
        if tenant_id is not None:
            query = query.where(Conversation.tenant_id == tenant_id)
        query = query.order_by(Outbox.next_attempt_at.asc().nullsfirst(), Outbox.key.asc()).limit(max(1, limit))
        if is_postgres(session):
            rows = list(session.scalars(query.with_for_update(skip_locked=True, of=Outbox)))
            for row in rows:
                new_token = int(row.fencing_token or 0) + 1
                row.status = "IN_FLIGHT"
                row.lease_owner = worker_id
                row.lease_expires_at = expires_at
                row.fencing_token = new_token
                claimed.append((row.key, new_token))
            return claimed
        candidate_keys = [row.key for row in session.scalars(query)]
    for key in candidate_keys:
        token = claim_outbox(sessions, key, worker_id, lease_seconds=lease_seconds, now=now)
        if token is not None:
            claimed.append((key, token))
    return claimed


def increment_outbox_attempt_fenced(sessions, key: str, worker_id: str, fencing_token: int) -> bool:
    """Increment outbox attempt count only if caller still holds the active lease."""
    now = datetime.now(timezone.utc)
    with sessions.begin() as session:
        result = session.execute(
            update(Outbox)
            .where(
                Outbox.key == key,
                Outbox.lease_owner == worker_id,
                Outbox.fencing_token == fencing_token,
                or_(Outbox.lease_expires_at.is_(None), Outbox.lease_expires_at > now),
            )
            .values(attempts=Outbox.attempts + 1),
            execution_options={"synchronize_session": False},
        )
        return (result.rowcount or 0) == 1


def renew_outbox_lease(sessions, key: str, worker_id: str, fencing_token: int, lease_seconds: int = 60) -> bool:
    now = datetime.now(timezone.utc)
    with sessions.begin() as session:
        result = session.execute(
            update(Outbox)
            .where(
                Outbox.key == key,
                Outbox.lease_owner == worker_id,
                Outbox.fencing_token == fencing_token,
                Outbox.lease_expires_at > now,
            )
            .values(lease_expires_at=now + timedelta(seconds=max(1, lease_seconds))),
            execution_options={"synchronize_session": False},
        )
        return (result.rowcount or 0) == 1


def complete_outbox_fenced(
    sessions,
    key: str,
    worker_id: str,
    fencing_token: int,
    new_status: str,
    next_attempt_at: datetime | None = None,
    last_error_class: str | None = None,
) -> bool:
    """Persist final/retry status only if the fencing token still matches the row."""
    with sessions.begin() as session:
        result = session.execute(
            update(Outbox)
            .where(
                Outbox.key == key,
                Outbox.lease_owner == worker_id,
                Outbox.fencing_token == fencing_token,
            )
            .values(
                status=new_status,
                lease_owner=None,
                lease_expires_at=None,
                next_attempt_at=next_attempt_at,
                last_error_class=last_error_class,
            ),
            execution_options={"synchronize_session": False},
        )
        return (result.rowcount or 0) == 1


def complete_outbox_and_update_conversation(
    sessions,
    key: str,
    worker_id: str,
    fencing_token: int,
    new_status: str,
    conversation_id: str,
    conv_updater,
    next_attempt_at: datetime | None = None,
    last_error_class: str | None = None,
) -> bool:
    """Atomically finalize outbox status AND update conversation in one DB transaction.

    Rolls back cleanly if the caller lost its fencing token so conversation state
    can never diverge from outbox status across crashes or competing workers.
    """
    with sessions.begin() as session:
        conv = session.get(Conversation, conversation_id)
        if conv is not None:
            lock_shipment_xact(session, conv.tenant_id, conv.awb)
            session.refresh(conv)
        result = session.execute(
            update(Outbox)
            .where(
                Outbox.key == key,
                Outbox.lease_owner == worker_id,
                Outbox.fencing_token == fencing_token,
            )
            .values(
                status=new_status,
                lease_owner=None,
                lease_expires_at=None,
                next_attempt_at=next_attempt_at,
                last_error_class=last_error_class,
            ),
            execution_options={"synchronize_session": False},
        )
        if (result.rowcount or 0) != 1:
            session.rollback()
            return False
        if conv is not None and conv_updater is not None:
            conv_updater(conv)
            conv.version = int(conv.version or 0) + 1
        return True


def claim_sync_checkpoint(
    sessions, tenant_id: str, worker_id: str, lease_seconds: int = 120, now: datetime | None = None
) -> int | None:
    now = _aware(now or datetime.now(timezone.utc))
    expires_at = now + timedelta(seconds=max(1, lease_seconds))
    with sessions.begin() as session:
        row = session.get(SyncCheckpoint, tenant_id)
        if row is None:
            try:
                with session.begin_nested():
                    session.add(SyncCheckpoint(
                        tenant_id=tenant_id, next_page=1, processed=0, state="running",
                        lease_owner=worker_id, lease_expires_at=expires_at, fencing_token=1,
                    ))
                    session.flush()
                return 1
            except IntegrityError:
                # Another worker won the first-time insert race.
                return None
        result = session.execute(
            update(SyncCheckpoint)
            .where(
                SyncCheckpoint.tenant_id == tenant_id,
                or_(SyncCheckpoint.lease_expires_at.is_(None), SyncCheckpoint.lease_expires_at <= now),
            )
            .values(
                state="running",
                lease_owner=worker_id,
                lease_expires_at=expires_at,
                fencing_token=SyncCheckpoint.fencing_token + 1,
            ),
            execution_options={"synchronize_session": False},
        )
        if (result.rowcount or 0) != 1:
            return None
        refreshed = session.get(SyncCheckpoint, tenant_id)
        return int(refreshed.fencing_token) if refreshed else None


def release_sync_checkpoint(
    sessions, tenant_id: str, worker_id: str, fencing_token: int, state: str = "complete"
) -> bool:
    with sessions.begin() as session:
        result = session.execute(
            update(SyncCheckpoint)
            .where(
                SyncCheckpoint.tenant_id == tenant_id,
                SyncCheckpoint.lease_owner == worker_id,
                SyncCheckpoint.fencing_token == fencing_token,
            )
            .values(state=state, lease_owner=None, lease_expires_at=None),
            execution_options={"synchronize_session": False},
        )
        return (result.rowcount or 0) == 1


class DatabaseRateLimiter:
    """Shared rolling 60s TMS rate limiter backed by PostgreSQL (or SQLite for tests)."""

    def __init__(self, sessions, limit: int = 25, reserve_interactive: int = 5):
        self.sessions = sessions
        self.limit = limit
        self.reserve_interactive = reserve_interactive

    def _try_acquire_sync(self, fingerprint: str, background: bool, now: datetime) -> tuple[bool, float]:
        window_start = now - timedelta(seconds=60)
        ceiling = max(1, self.limit - self.reserve_interactive) if background else self.limit
        with self.sessions.begin() as session:
            if is_postgres(session):
                lock_id = _advisory_lock_id(f"tms-rate:{fingerprint}")
                session.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": lock_id})
            session.execute(
                delete(TmsRateEvent).where(
                    TmsRateEvent.key_fingerprint == fingerprint,
                    TmsRateEvent.created_at <= window_start,
                )
            )
            rows = list(session.scalars(
                select(TmsRateEvent.created_at)
                .where(TmsRateEvent.key_fingerprint == fingerprint)
                .order_by(TmsRateEvent.created_at.asc())
            ))
            if len(rows) < ceiling:
                session.add(TmsRateEvent(
                    id=uuid.uuid4().hex,
                    key_fingerprint=fingerprint,
                    created_at=now,
                    background=bool(background),
                ))
                return True, 0.0
            oldest = _aware(rows[len(rows) - ceiling])
            delay = max(0.05, 60.0 - (now - oldest).total_seconds())
            return False, delay

    async def acquire(self, key: str, max_wait: float | None = None, background: bool = False):
        fingerprint = hashlib.sha256(key.encode("utf-8")).hexdigest()
        started = time.monotonic()
        while True:
            ok, delay = await asyncio.to_thread(
                self._try_acquire_sync, fingerprint, background, datetime.now(timezone.utc)
            )
            if ok:
                return
            if max_wait is not None and (time.monotonic() - started + delay) > max_wait:
                raise httpx.TransportError("TMS rate limit budget exhausted")
            await asyncio.sleep(delay)


def record_heartbeat(sessions, worker_id: str, role: str, status: str = "ok", meta: dict | None = None) -> None:
    now = datetime.now(timezone.utc)
    safe_meta = {
        k: v for k, v in (meta or {}).items()
        if isinstance(k, str) and isinstance(v, (int, float, bool, str)) and len(str(v)) <= 64
    }
    with sessions.begin() as session:
        row = session.get(WorkerHeartbeat, worker_id)
        if row is None:
            session.add(WorkerHeartbeat(
                worker_id=worker_id, role=role, last_seen_at=now, status=status, meta=safe_meta
            ))
        else:
            row.role = role
            row.last_seen_at = now
            row.status = status
            row.meta = safe_meta


def worker_health_summary(sessions, stale_seconds: int = 90, tenant_id: str | None = None) -> dict:
    now = datetime.now(timezone.utc)
    with sessions() as session:
        workers = list(session.scalars(select(WorkerHeartbeat)))
        query = select(Outbox).where(Outbox.status.in_(["PENDING", "IN_FLIGHT", "NEEDS_REVIEW", "DEAD_LETTER"]))
        if tenant_id is not None:
            query = query.join(Conversation, Outbox.conversation_id == Conversation.id).where(
                Conversation.tenant_id == tenant_id
            )
        active_outbox = list(session.scalars(query))
        items = []
        stale_count = 0
        for w in workers:
            seen = _aware(w.last_seen_at)
            age = max(0.0, (now - seen).total_seconds()) if seen else None
            stale = age is None or age > stale_seconds
            if stale:
                stale_count += 1
            items.append({
                "worker_id": w.worker_id,
                "role": w.role,
                "status": "stale" if stale else w.status,
                "last_seen_age_seconds": round(age, 1) if age is not None else None,
            })
        return {
            "workers": items,
            "stale_workers": stale_count,
            "outbox_pending": sum(1 for r in active_outbox if r.status == "PENDING"),
            "outbox_in_flight": sum(1 for r in active_outbox if r.status == "IN_FLIGHT"),
            "outbox_needs_review": sum(1 for r in active_outbox if r.status == "NEEDS_REVIEW"),
            "outbox_dead_letter": sum(1 for r in active_outbox if r.status == "DEAD_LETTER"),
        }
