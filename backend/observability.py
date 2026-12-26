"""Tenant-scoped operational signals. Thresholds are advisory for the pilot."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from backend.store import Conversation, InboundEvent, OutboundMessage, Outbox


def operational_summary(session, tenant, now=None):
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=15)
    base = OutboundMessage.tenant_id == tenant

    def count(query):
        return session.scalar(query) or 0

    queued = count(select(func.count()).select_from(OutboundMessage).where(
        base, OutboundMessage.status.in_(["QUEUED", "SENDING"])))
    oldest = session.scalar(select(func.min(OutboundMessage.created_at)).where(
        base, OutboundMessage.status.in_(["QUEUED", "SENDING"])))
    if oldest and oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=timezone.utc)
    age = max(0, (now - oldest).total_seconds()) if oldest else None
    unknown = count(select(func.count()).select_from(OutboundMessage).where(
        base, OutboundMessage.status == "UNKNOWN_NEEDS_REVIEW"))
    recent_failures = count(select(func.count()).select_from(OutboundMessage).where(
        base, OutboundMessage.updated_at >= cutoff, OutboundMessage.status == "FAILED"))
    latency = session.scalar(select(func.avg(OutboundMessage.provider_latency_ms)).where(
        base, OutboundMessage.updated_at >= cutoff))
    routing = count(select(func.count()).select_from(InboundEvent).where(
        InboundEvent.tenant_id == tenant, InboundEvent.status == "routing_review"))
    discrepancies = count(select(func.count()).select_from(Outbox).join(
        Conversation, Outbox.conversation_id == Conversation.id).where(
            Conversation.tenant_id == tenant, Outbox.status.in_(["NEEDS_REVIEW", "DEAD_LETTER"])))
    alerts = []
    if age is not None and age > 300:
        alerts.append("outbound_backlog_over_5m")
    if unknown:
        alerts.append("unknown_send_requires_review")
    if routing:
        alerts.append("inbound_routing_requires_review")
    if discrepancies:
        alerts.append("tms_operations_require_review")
    if recent_failures >= 3:
        alerts.append("three_send_failures_in_15m")
    return {"outbound_backlog": queued, "oldest_backlog_seconds": age,
            "unknown_sends": unknown, "failed_sends_15m": recent_failures,
            "mean_provider_latency_ms_15m": round(float(latency), 1) if latency is not None else None,
            "routing_reviews": routing, "tms_review_or_dead_letter": discrepancies,
            "alerts": alerts}
