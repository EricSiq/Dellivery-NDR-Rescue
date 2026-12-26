from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, JSON, String, Text, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from backend.config import get_settings

Base = declarative_base()


def database_url(value):
    if value.startswith("postgres://"):
        return "postgresql+psycopg://" + value.removeprefix("postgres://")
    if value.startswith("postgresql://"):
        return "postgresql+psycopg://" + value.removeprefix("postgresql://")
    return value


url = database_url(get_settings().database_url)
engine = create_engine(url, pool_pre_ping=True, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
Session = sessionmaker(bind=engine, expire_on_commit=False)


class Conversation(Base):
    __tablename__ = "conversations"
    id = Column(String, primary_key=True)
    awb = Column(String, nullable=False)
    ndr_id = Column(String, nullable=False)
    credential = Column(Text, nullable=False)
    tenant_id = Column(String, default="", nullable=False, index=True)
    state = Column(String, default="AWAITING_CUSTOMER", nullable=False)
    pending = Column(JSON, nullable=True)
    events = Column(JSON, default=list, nullable=False)
    suppressed = Column(Boolean, default=False, nullable=False)
    version = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    ndr_at = Column(DateTime(timezone=True), nullable=True)
    reminder_sent = Column(Boolean, default=False, nullable=False)
    suspected_fake_attempt = Column(Boolean, default=False, nullable=False)
    reason_code = Column(String, default="", nullable=False)
    brand = Column(String, default="", nullable=False)


class Outbox(Base):
    __tablename__ = "tms_outbox"
    key = Column(String, primary_key=True)
    conversation_id = Column(String, nullable=False, index=True)
    action = Column(String, nullable=False)
    payload = Column(JSON, nullable=False)
    status = Column(String, default="PENDING", nullable=False)
    attempts = Column(Integer, default=0, nullable=False)
    next_attempt_at = Column(DateTime(timezone=True), nullable=True)
    lease_owner = Column(String, nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    fencing_token = Column(Integer, default=0, nullable=False)
    last_error_class = Column(String, nullable=True)
    pre_timeline_count = Column(Integer, nullable=True)


class ConversationMemory(Base):
    __tablename__ = "conversation_memory"
    id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False, index=True)
    conversation_id = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    source = Column(String, nullable=False)
    facts = Column(JSON, nullable=False)


class BrandConfig(Base):
    __tablename__ = "brand_configs"
    tenant_id = Column(String, primary_key=True)
    brand = Column(String, primary_key=True)
    tone = Column(String, default="neutral", nullable=False)
    allowed_actions = Column(JSON, default=list, nullable=False)
    allowed_languages = Column(JSON, default=lambda: ["en", "hinglish", "hi", "ta"], nullable=False)


class PilotCohortShipment(Base):
    __tablename__ = "pilot_cohort_shipments"
    tenant_id = Column(String, primary_key=True)
    cohort_id = Column(String, primary_key=True)
    awb = Column(String, primary_key=True)
    status = Column(String, nullable=False)
    channel_cost_inr = Column(Float, nullable=True)
    voice_cost_inr = Column(Float, nullable=True)


class ShipmentObservation(Base):
    __tablename__ = "shipment_observations"
    tenant_id = Column(String, primary_key=True)
    awb = Column(String, primary_key=True)
    status = Column(String, nullable=False)
    observed_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class SyncCheckpoint(Base):
    __tablename__ = "sync_checkpoints"
    tenant_id = Column(String, primary_key=True)
    next_page = Column(Integer, default=1, nullable=False)
    processed = Column(Integer, default=0, nullable=False)
    state = Column(String, default="idle", nullable=False)
    lease_owner = Column(String, nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    fencing_token = Column(Integer, default=0, nullable=False)


class TmsRateEvent(Base):
    __tablename__ = "tms_rate_events"
    id = Column(String, primary_key=True)
    key_fingerprint = Column(String, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    background = Column(Boolean, default=False, nullable=False)


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    worker_id = Column(String, primary_key=True)
    role = Column(String, nullable=False)
    last_seen_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    status = Column(String, default="ok", nullable=False)
    meta = Column(JSON, default=dict, nullable=False)


class ChannelIdentity(Base):
    __tablename__ = "channel_identities"
    channel = Column(String, primary_key=True)
    external_id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False, index=True)
    enabled = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class InboundEvent(Base):
    __tablename__ = "inbound_events"
    provider_event_id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False, index=True)
    channel = Column(String, nullable=False)
    external_id = Column(String, nullable=False)
    conversation_id = Column(String, nullable=True, index=True)
    payload_hash = Column(String, nullable=False)
    payload = Column(JSON, nullable=True)
    status = Column(String, default="persisted", nullable=False, index=True)
    error_class = Column(String, nullable=True)
    lease_owner = Column(String, nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    fencing_token = Column(Integer, default=0, nullable=False)
    received_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    processed_at = Column(DateTime(timezone=True), nullable=True)


class InboundReceipt(Base):
    __tablename__ = "inbound_receipts"
    event_id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False, index=True)
    conversation_id = Column(String, nullable=False, index=True)
    stage = Column(String, default="applied", nullable=False)
    operation_key = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class ChannelBinding(Base):
    __tablename__ = "channel_bindings"
    channel = Column(String, primary_key=True)
    external_id = Column(String, primary_key=True)
    sender_id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False, index=True)
    conversation_id = Column(String, nullable=False, index=True)
    enabled = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class ShipmentChannelAssociation(Base):
    __tablename__ = "shipment_channel_associations"
    conversation_id = Column(String, primary_key=True)
    channel = Column(String, primary_key=True, index=True)
    external_id = Column(String, primary_key=True)
    sender_id = Column(String, primary_key=True, index=True)
    tenant_id = Column(String, nullable=False, index=True)
    enabled = Column(Boolean, nullable=False, default=True)


class RecipientSuppression(Base):
    __tablename__ = "recipient_suppressions"
    tenant_id = Column(String, primary_key=True)
    channel = Column(String, primary_key=True)
    sender_id = Column(String, primary_key=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class TenantCredential(Base):
    __tablename__ = "tenant_credentials"
    tenant_id = Column(String, primary_key=True)
    tms_api_key_encrypted = Column(Text, nullable=False)
    updated_by = Column(String, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class OutboundMessage(Base):
    __tablename__ = "outbound_messages"
    id = Column(String, primary_key=True)
    idempotency_key = Column(String, nullable=False, unique=True, index=True)
    tenant_id = Column(String, nullable=False, index=True)
    conversation_id = Column(String, nullable=False, index=True)
    channel = Column(String, nullable=False)
    kind = Column(String, nullable=False)
    template_name = Column(String, nullable=False)
    payload = Column(JSON, nullable=False)
    status = Column(String, default="QUEUED", nullable=False, index=True)
    provider_message_id = Column(String, nullable=True, index=True)
    attempts = Column(Integer, default=0, nullable=False)
    next_attempt_at = Column(DateTime(timezone=True), nullable=True)
    lease_owner = Column(String, nullable=True)
    lease_expires_at = Column(DateTime(timezone=True), nullable=True)
    fencing_token = Column(Integer, default=0, nullable=False)
    error_class = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    receipt_at = Column(DateTime(timezone=True), nullable=True)
    provider_latency_ms = Column(Integer, nullable=True)


class LegalHold(Base):
    __tablename__ = "legal_holds"
    id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False, index=True)
    conversation_id = Column(String, nullable=False, index=True)
    reason_code = Column(String, nullable=False)
    active = Column(Boolean, default=True, nullable=False, index=True)
    created_by = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    released_at = Column(DateTime(timezone=True), nullable=True)


class RetentionCheckpoint(Base):
    __tablename__ = "retention_checkpoints"
    tenant_id = Column(String, primary_key=True)
    category = Column(String, primary_key=True)
    deleted_count = Column(Integer, default=0, nullable=False)
    skipped_hold_count = Column(Integer, default=0, nullable=False)
    last_run_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    state = Column(String, default="idle", nullable=False)


class DeletionRequest(Base):
    __tablename__ = "deletion_requests"
    id = Column(String, primary_key=True)
    tenant_id = Column(String, nullable=False, index=True)
    target_id = Column(String, nullable=False, index=True)
    requested_by = Column(String, nullable=False)
    status = Column(String, nullable=False)
    summary = Column(JSON, default=dict, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)


def initialize():
    from backend.migrations import upgrade

    upgrade(engine)
