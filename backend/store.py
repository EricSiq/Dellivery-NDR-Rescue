from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, JSON, String, Text, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from backend.config import get_settings

Base = declarative_base()
engine = create_engine(get_settings().database_url, pool_pre_ping=True,
                       connect_args={"check_same_thread": False} if get_settings().database_url.startswith("sqlite") else {})
Session = sessionmaker(bind=engine, expire_on_commit=False)


class Conversation(Base):
    __tablename__ = "conversations"
    id = Column(String, primary_key=True)
    awb = Column(String, nullable=False)
    ndr_id = Column(String, nullable=False)
    credential = Column(Text, nullable=False)
    state = Column(String, default="AWAITING_CUSTOMER", nullable=False)
    pending = Column(JSON, nullable=True)
    events = Column(JSON, default=list, nullable=False)
    suppressed = Column(Boolean, default=False, nullable=False)
    version = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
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


def initialize():
    Base.metadata.create_all(engine)
