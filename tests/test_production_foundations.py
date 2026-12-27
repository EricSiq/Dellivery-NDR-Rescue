"""Phase 1 tests: versioned migrations, MultiFernet rotation, redacted logs, and production RBAC."""
import json
import logging

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, text

from backend import auth, config, crypto, eval_api, logging_config, main, migrations, store


def _prod_principals():
    viewer_tok = "tok-viewer-a"
    op_tok = "tok-operator-a"
    admin_tok = "tok-admin-a"
    other_admin_tok = "tok-admin-b"
    payload = [
        {"token_sha256": auth.hash_token(viewer_tok), "tenant_id": "tenant-a", "role": "viewer", "actor_id": "viewer-a"},
        {"token_sha256": auth.hash_token(op_tok), "tenant_id": "tenant-a", "role": "operator", "actor_id": "op-a"},
        {"token_sha256": auth.hash_token(admin_tok), "tenant_id": "tenant-a", "role": "admin", "actor_id": "admin-a"},
        {"token_sha256": auth.hash_token(other_admin_tok), "tenant_id": "tenant-b", "role": "admin", "actor_id": "admin-b"},
    ]
    return json.dumps(payload), {
        "viewer_a": viewer_tok,
        "op_a": op_tok,
        "admin_a": admin_tok,
        "admin_b": other_admin_tok,
    }


def _isolated_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'p1.db'}", connect_args={"check_same_thread": False})
    sessions = store.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(store, "Session", sessions)
    monkeypatch.setattr(eval_api, "Session", sessions)
    from backend import ops
    monkeypatch.setattr(ops, "Session", sessions)
    store.initialize()
    return engine, sessions


def test_versioned_migrations_upgrade_and_idempotency(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE conversations (id VARCHAR PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE tms_outbox (key VARCHAR PRIMARY KEY)"))
    first = migrations.upgrade(engine)
    assert "001_baseline_schema" in first
    assert migrations.applied_versions(engine)[0] == "001_baseline_schema"
    # Second run is a no-op.
    assert migrations.upgrade(engine) == []
    cols = {c["name"] for c in inspect(engine).get_columns("conversations")}
    assert {"tenant_id", "ndr_at"} <= cols
    engine.dispose()


def test_multifernet_key_rotation(monkeypatch):
    old_key = Fernet.generate_key().decode()
    new_key = Fernet.generate_key().decode()

    monkeypatch.setattr(crypto, "get_settings", lambda: config.Settings(encryption_key=old_key))
    sealed_old = crypto.seal({"customer": "secret address"})
    assert "encrypted" in sealed_old

    # Rotate to new primary while keeping old key in previous list.
    monkeypatch.setattr(
        crypto,
        "get_settings",
        lambda: config.Settings(encryption_key=new_key, encryption_previous_keys=old_key),
    )
    assert crypto.unseal(sealed_old) == {"customer": "secret address"}
    rotated = crypto.rotate_sealed(sealed_old)
    assert rotated["encrypted"] != sealed_old["encrypted"]

    # After dropping old key, rotated ciphertext decrypts while old ciphertext fails.
    monkeypatch.setattr(crypto, "get_settings", lambda: config.Settings(encryption_key=new_key))
    assert crypto.unseal(rotated) == {"customer": "secret address"}
    with pytest.raises(ValueError):
        crypto.unseal(sealed_old)


def test_redacting_json_formatter_and_correlation_id():
    formatter = logging_config.RedactingJsonFormatter()
    token = logging_config.correlation_id_var.set("req-1234")
    try:
        record = logging.LogRecord(
            name="test.logger",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Authorization: Bearer supersecretvalue123 phone +91 9876543210 email a@example.com api_key=abc12345",
            args=(),
            exc_info=None,
        )
        line = formatter.format(record)
        data = json.loads(line)
        assert data["correlation_id"] == "req-1234"
        assert "supersecretvalue123" not in line
        assert "9876543210" not in line
        assert "a@example.com" not in line
        assert "abc12345" not in line
    finally:
        logging_config.correlation_id_var.reset(token)


def test_production_auth_validation_rejects_unsafe_modes():
    principals_json, _ = _prod_principals()
    with pytest.raises(RuntimeError, match="ENABLE_EVAL_HOOKS"):
        auth.validate_auth_configuration(
            config.Settings(auth_mode="production", enable_eval_hooks=True, production_principals_json=principals_json)
        )
    with pytest.raises(RuntimeError, match="DEMO_LOCAL_TMS"):
        auth.validate_auth_configuration(
            config.Settings(auth_mode="production", demo_local_tms=True, production_principals_json=principals_json)
        )
    with pytest.raises(RuntimeError, match="PRODUCTION_PRINCIPALS_JSON"):
        auth.validate_auth_configuration(config.Settings(
            auth_mode="production", production_principals_json="",
            coordinator_mode="database", require_postgres=True,
        ))


def test_production_principals_cache_reuses_parsed_tuple():
    auth._parse_production_principals_cached.cache_clear()
    principals_json, _ = _prod_principals()
    first = auth._parse_production_principals_cached(principals_json)
    second = auth._parse_production_principals_cached(principals_json)
    assert first is second
    assert isinstance(first, tuple)
    assert auth._parse_production_principals_cached.cache_info().hits >= 1


def test_cached_auth_respects_role_changes_and_revocation(monkeypatch):
    from starlette.requests import Request
    from fastapi import HTTPException

    principals_json, tokens = _prod_principals()
    settings = config.Settings(auth_mode="production", production_principals_json=principals_json)
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    request = Request({"type": "http", "headers": [
        (b"authorization", ("Bearer " + tokens["viewer_a"]).encode())]})
    auth._parse_production_principals_cached.cache_clear()
    try:
        assert auth.authenticate_request(request).role == "viewer"
        entries = json.loads(principals_json)
        viewer_hash = auth.hash_token(tokens["viewer_a"])
        for entry in entries:
            if entry["token_sha256"] == viewer_hash:
                entry["role"] = "operator"
        settings.production_principals_json = json.dumps(entries)
        assert auth.authenticate_request(request).role == "operator"
        settings.production_principals_json = json.dumps([
            entry for entry in entries if entry["token_sha256"] != viewer_hash])
        with pytest.raises(HTTPException) as revoked:
            auth.authenticate_request(request)
        assert revoked.value.status_code == 403
    finally:
        auth._parse_production_principals_cached.cache_clear()


def test_production_rbac_and_tenant_isolation(tmp_path, monkeypatch):
    engine, sessions = _isolated_db(tmp_path, monkeypatch)
    key = Fernet.generate_key().decode()
    principals_json, tokens = _prod_principals()
    prod_settings = config.Settings(
        auth_mode="production",
        encryption_key=key,
        enable_eval_hooks=True,  # still blocked in production mode
        production_principals_json=principals_json,
        allow_production_transcript_reveal=False,
    )
    monkeypatch.setattr(auth, "get_settings", lambda: prod_settings)
    monkeypatch.setattr(eval_api, "get_settings", lambda: prod_settings)
    monkeypatch.setattr(crypto, "get_settings", lambda: prod_settings)
    from backend import ops
    monkeypatch.setattr(ops, "get_settings", lambda: prod_settings)

    with sessions.begin() as session:
        session.add(store.Conversation(
            id="conv-a", awb="AWB-A", ndr_id="NDR-A", tenant_id="tenant-a",
            credential=crypto.encrypt_text("dummy"), state="AWAITING_CUSTOMER",
            events=[{"type": "opening", "text": "hi", "language": "en"}],
        ))
        session.add(store.Conversation(
            id="conv-b", awb="AWB-B", ndr_id="NDR-B", tenant_id="tenant-b",
            credential=crypto.encrypt_text("dummy"), state="AWAITING_CUSTOMER",
            events=[{"type": "opening", "text": "hi", "language": "en"}],
        ))

    client = TestClient(main.app)
    try:
        # Anonymous eval hooks stay disabled in production mode even if flag is true.
        assert client.post("/api/eval/conversations", json={"awb": "AWB-A", "tms_api_key": "k"}).status_code == 404
        # Basic Auth rejected in production mode.
        assert client.get("/api/ops/conversations", auth=("demo", "demo")).status_code == 401
        # Invalid bearer token rejected.
        assert client.get("/api/ops/conversations", headers={"Authorization": "Bearer wrong"}).status_code == 403
        # Safe correlation ID echoed back; invalid one replaced.
        resp = client.get(
            "/api/ops/conversations",
            headers={"Authorization": f"Bearer {tokens['viewer_a']}", "X-Correlation-ID": "trace-abc_1"},
        )
        assert resp.status_code == 200
        assert resp.headers["X-Correlation-ID"] == "trace-abc_1"
        assert [c["id"] for c in resp.json()] == ["conv-a"]

        # Viewer cannot take over or edit brand policy.
        assert client.post(
            "/api/ops/conversations/conv-a/takeover",
            headers={"Authorization": f"Bearer {tokens['viewer_a']}"},
        ).status_code == 403
        assert client.put(
            "/api/ops/brands/Wakefit",
            headers={"Authorization": f"Bearer {tokens['op_a']}"},
            json={"tone": "formal", "allowed_actions": ["reattempt"]},
        ).status_code == 403

        # Operator can take over own tenant, cannot touch tenant-b.
        assert client.post(
            "/api/ops/conversations/conv-a/takeover",
            headers={"Authorization": f"Bearer {tokens['op_a']}"},
        ).status_code == 200
        assert client.post(
            "/api/ops/conversations/conv-b/takeover",
            headers={"Authorization": f"Bearer {tokens['op_a']}"},
        ).status_code == 404

        # Admin can update brand policy; transcript reveal stays blocked unless explicitly enabled.
        assert client.put(
            "/api/ops/brands/Wakefit",
            headers={"Authorization": f"Bearer {tokens['admin_a']}"},
            json={"tone": "friendly", "allowed_actions": ["reattempt"]},
        ).status_code == 200
        assert client.get(
            "/api/ops/conversations/conv-a/transcript",
            headers={"Authorization": f"Bearer {tokens['admin_a']}"},
        ).status_code == 403

        # Cross-tenant admin cannot read tenant-a.
        assert client.get(
            "/api/ops/conversations/conv-a/explain",
            headers={"Authorization": f"Bearer {tokens['admin_b']}"},
        ).status_code == 404

        # Demo-only endpoints blocked in production mode.
        assert client.post(
            "/api/ops/demo/fault",
            headers={"Authorization": f"Bearer {tokens['admin_a']}"},
            json={"fault": "wrong_slot"},
        ).status_code == 403
    finally:
        engine.dispose()
