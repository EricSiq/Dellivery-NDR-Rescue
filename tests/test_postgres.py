"""Optional PostgreSQL integration check using an isolated, randomly named schema."""
import os
import uuid

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from backend import memory, store


def test_postgres_schema_and_outbox(monkeypatch):
    url = os.environ.get("TEST_POSTGRES_URL")
    if not url:
        pytest.skip("Set TEST_POSTGRES_URL to an isolated PostgreSQL test database")
    schema = "test_rescue_" + uuid.uuid4().hex
    admin = create_engine(store.database_url(url))
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    engine = create_engine(store.database_url(url), connect_args={"options": f"-csearch_path={schema}"})
    try:
        monkeypatch.setattr(store, "engine", engine)
        store.initialize()
        assert "next_attempt_at" in {column["name"] for column in inspect(engine).get_columns("tms_outbox")}
        sessions = sessionmaker(bind=engine)
        with sessions.begin() as session:
            session.add(store.Conversation(id="test", awb="test-awb", ndr_id="test-ndr",
                                           tenant_id="test-tenant", credential="ciphertext"))
            session.add(store.Outbox(key="test-key", conversation_id="test", action="opt_out", payload={}))
        with sessions() as session:
            assert session.get(store.Outbox, "test-key").attempts == 0
            assert session.get(store.Conversation, "test").tenant_id == "test-tenant"
        monkeypatch.setattr(memory, "MAX_ENTRIES", 2)
        with sessions.begin() as session:
            conversation = session.get(store.Conversation, "test")
            for _ in range(3):
                memory.record(session, conversation, "turn", "en", "prepaid")
            assert len(memory.entries(session, conversation)) == 2
            assert memory.remove(session, "other-tenant", "test") == 0
            assert memory.remove(session, "test-tenant", "test") == 2
    finally:
        engine.dispose()
        # Only the uniquely named schema created above is removed.
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()
