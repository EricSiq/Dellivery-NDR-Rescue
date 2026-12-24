from sqlalchemy import create_engine, inspect, text

from backend import store


def test_additive_demo_schema_upgrade(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE conversations (id VARCHAR PRIMARY KEY)"))
        connection.execute(text("CREATE TABLE tms_outbox (key VARCHAR PRIMARY KEY)"))
    monkeypatch.setattr(store, "engine", engine)
    store.initialize()
    store.initialize()
    schema = inspect(engine)
    assert {"tenant_id", "ndr_at"} <= {c["name"] for c in schema.get_columns("conversations")}
    assert {"attempts", "next_attempt_at"} <= {c["name"] for c in schema.get_columns("tms_outbox")}
    engine.dispose()
