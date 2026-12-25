from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, JSON, String, Text, create_engine, inspect, text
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


def initialize():
    Base.metadata.create_all(engine)
    # Additive upgrades for early demo databases created before migrations existed.
    with engine.begin() as connection:
        inspector = inspect(connection)
        for table, column, definition in (
            ("conversations", "tenant_id", "VARCHAR NOT NULL DEFAULT ''"),
            ("conversations", "ndr_at", "TIMESTAMP WITH TIME ZONE NULL"),
            ("tms_outbox", "attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("tms_outbox", "next_attempt_at", "TIMESTAMP WITH TIME ZONE NULL"),
            ("brand_configs", "allowed_languages", "JSON NOT NULL DEFAULT '[\"en\",\"hinglish\",\"hi\",\"ta\"]'"),
        ):
            if column not in {entry["name"] for entry in inspector.get_columns(table)}:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_conversations_tenant_id ON conversations (tenant_id)"))
