"""Phase 4 tests: retention dry-run/expiry, legal holds, opt-out tombstone, deletion audit, and key rotation."""
from datetime import datetime, timedelta, timezone
import json

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import auth, config, crypto, eval_api, main, ops, retention, store


def _setup(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'ret.db'}", connect_args={"check_same_thread": False})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    old_key = Fernet.generate_key().decode()
    admin_a = "tok-admin-a"
    admin_b = "tok-admin-b"
    principals = json.dumps([
        {"token_sha256": auth.hash_token(admin_a), "tenant_id": "t-a", "role": "admin", "actor_id": "admin-a"},
        {"token_sha256": auth.hash_token(admin_b), "tenant_id": "t-b", "role": "admin", "actor_id": "admin-b"},
    ])
    settings = config.Settings(
        auth_mode="production",
        encryption_key=old_key,
        production_principals_json=principals,
        retention_enabled=False,
        memory_retention_days=7,
    )
    monkeypatch.setattr(store, "engine", engine)
    monkeypatch.setattr(store, "Session", sessions)
    monkeypatch.setattr(eval_api, "Session", sessions)
    monkeypatch.setattr(ops, "Session", sessions)
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(ops, "get_settings", lambda: settings)
    monkeypatch.setattr(crypto, "get_settings", lambda: settings)
    monkeypatch.setattr(retention, "get_settings", lambda: settings)
    store.initialize()
    return engine, sessions, old_key, admin_a, admin_b, principals


def test_retention_dry_run_holds_suppression_and_unresolved(tmp_path, monkeypatch):
    engine, sessions, _, admin_a, admin_b, _ = _setup(tmp_path, monkeypatch)
    try:
        old_time = datetime.now(timezone.utc) - timedelta(days=30)
        new_time = datetime.now(timezone.utc) - timedelta(days=1)
        with sessions.begin() as session:
            # Expired, opted-out -> scrubbed, suppression tombstone preserved.
            session.add(store.Conversation(
                id="c-exp", awb="AWB1", ndr_id="N1", tenant_id="t-a",
                credential=crypto.encrypt_text("k1"), state="OPTED_OUT", suppressed=True,
                pending={"draft_action": "reattempt", "draft": crypto.seal({"slot": "morning"})},
                created_at=old_time,
                events=[{"type": "turn", "customer": "secret road", "transcript_sealed": crypto.seal({"customer": "123 Main Rd"}),
                         "at": old_time.isoformat(), "language": "en"}],
            ))
            # Expired, legal hold -> protected.
            session.add(store.Conversation(
                id="c-hold", awb="AWB2", ndr_id="N2", tenant_id="t-a",
                credential=crypto.encrypt_text("k2"), state="RESOLVED", created_at=old_time,
                events=[{"type": "turn", "customer": "held", "transcript_sealed": crypto.seal({"customer": "held"}),
                         "at": old_time.isoformat()}],
            ))
            # Expired, unresolved outbox -> protected.
            session.add(store.Conversation(
                id="c-unres", awb="AWB3", ndr_id="N3", tenant_id="t-a",
                credential=crypto.encrypt_text("k3"), state="WRITING_TO_TMS", created_at=old_time,
                events=[{"type": "turn", "customer": "unres", "transcript_sealed": crypto.seal({"customer": "unres"}),
                         "at": old_time.isoformat()}],
            ))
            session.add(store.Outbox(key="op-unres", conversation_id="c-unres", action="reattempt",
                                     payload=crypto.seal({"slot": "morning"}), status="NEEDS_REVIEW"))
            # Fresh conversation -> untouched.
            session.add(store.Conversation(
                id="c-fresh", awb="AWB4", ndr_id="N4", tenant_id="t-a",
                credential=crypto.encrypt_text("k4"), state="AWAITING_CUSTOMER", created_at=new_time,
                events=[{"type": "turn", "customer": "fresh", "transcript_sealed": crypto.seal({"customer": "fresh"}),
                         "at": new_time.isoformat()}],
            ))
            # Other tenant -> untouched + isolated from health counts.
            session.add(store.Conversation(
                id="c-other", awb="AWB-B", ndr_id="NB", tenant_id="t-b",
                credential=crypto.encrypt_text("kb"), state="WRITING_TO_TMS", created_at=old_time, events=[],
            ))
            session.add(store.Outbox(key="op-b", conversation_id="c-other", action="reattempt",
                                     payload=crypto.seal({"slot": "evening"}), status="DEAD_LETTER"))
            # Terminal outbound message gets redacted when conversation scrubbed.
            session.add(store.OutboundMessage(
                id="om1", idempotency_key="omk1", tenant_id="t-a", conversation_id="c-exp",
                channel="whatsapp", kind="reminder", template_name="ndr_reminder",
                payload=crypto.seal({"body": "private reminder"}), status="DELIVERED",
            ))

        hold = retention.create_legal_hold(sessions, "t-a", "c-hold", "DISPUTE", "admin-a")

        # Worker health counts are strictly tenant-scoped.
        client = TestClient(main.app)
        h_a = client.get("/api/ops/health/workers", headers={"Authorization": f"Bearer {admin_a}"}).json()
        assert h_a["outbox_needs_review"] == 1
        assert h_a["outbox_dead_letter"] == 0  # t-b's dead letter must NOT leak to t-a!

        # Destructive retention API is refused when RETENTION_ENABLED=false.
        assert client.post(
            "/api/ops/retention/run", headers={"Authorization": f"Bearer {admin_a}"},
            json={"dry_run": False},
        ).status_code == 403

        # Dry-run sees 3 candidates, 1 scrubbed, 1 hold, 1 unresolved, and changes nothing.
        dry = retention.run_retention(sessions, "t-a", dry_run=True, retention_days=7)
        assert dry["candidates"] == 3
        assert dry["scrubbed"] == 1
        assert dry["skipped_legal_hold"] == 1
        assert dry["skipped_unresolved_outbox"] == 1
        with sessions() as session:
            assert session.get(store.Conversation, "c-exp").pending is not None

        # Real retention run scrubs c-exp only, preserving suppression tombstone.
        real = retention.run_retention(sessions, "t-a", dry_run=False, retention_days=7)
        assert real["scrubbed"] == 1
        with sessions() as session:
            c_exp = session.get(store.Conversation, "c-exp")
            assert c_exp.suppressed is True
            assert c_exp.pending is None
            assert "transcript_sealed" not in c_exp.events[0]
            assert c_exp.events[0]["redacted"] is True
            assert session.get(store.OutboundMessage, "om1").payload == {"redacted": True}
            # Held, unresolved, and fresh remain intact.
            assert "transcript_sealed" in session.get(store.Conversation, "c-hold").events[0]
            assert "transcript_sealed" in session.get(store.Conversation, "c-unres").events[0]
            assert "transcript_sealed" in session.get(store.Conversation, "c-fresh").events[0]

        # Explicit deletion is blocked while hold is active, succeeds once released, and is idempotent.
        assert retention.execute_deletion_request(sessions, "t-a", "c-hold", "admin-a")["status"] == "BLOCKED_LEGAL_HOLD"
        # Cross-tenant release blocked.
        assert client.post(
            f"/api/ops/legal-holds/{hold['id']}/release",
            headers={"Authorization": f"Bearer {admin_b}"},
        ).status_code == 404
        retention.release_legal_hold(sessions, "t-a", hold["id"])
        d1 = retention.execute_deletion_request(sessions, "t-a", "c-hold", "admin-a")
        d2 = retention.execute_deletion_request(sessions, "t-a", "c-hold", "admin-a")
        assert d1["status"] == "COMPLETED"
        assert d2["status"] == "ALREADY_DELETED"
        assert "held" not in json.dumps(d1["summary"])
    finally:
        engine.dispose()


def test_rotate_tenant_ciphertexts_allows_dropping_old_key(tmp_path, monkeypatch):
    engine, sessions, old_key, _, _, principals = _setup(tmp_path, monkeypatch)
    try:
        with sessions.begin() as session:
            session.add(store.Conversation(
                id="c1", awb="AWB1", ndr_id="N1", tenant_id="t-a",
                credential=crypto.encrypt_text("secret-cred"), state="AWAITING_CONFIRMATION",
                pending={"action": "reattempt", "payload": crypto.seal({"slot": "morning"})},
                events=[{"type": "turn", "transcript_sealed": crypto.seal({"customer": "hello"})}],
            ))
            session.add(store.Outbox(key="op1", conversation_id="c1", action="reattempt",
                                     payload=crypto.seal({"slot": "morning"}), status="PENDING"))
            session.add(store.OutboundMessage(
                id="om1", idempotency_key="omk1", tenant_id="t-a", conversation_id="c1",
                channel="whatsapp", kind="opening", template_name="ndr_opening",
                payload=crypto.seal({"body": "hi"}), status="QUEUED",
            ))

        new_key = Fernet.generate_key().decode()
        rot_settings = config.Settings(
            auth_mode="production", encryption_key=new_key, encryption_previous_keys=old_key,
            production_principals_json=principals,
        )
        monkeypatch.setattr(crypto, "get_settings", lambda: rot_settings)
        res = retention.rotate_tenant_ciphertexts(sessions, "t-a", limit=1, offset=0)
        assert res == {"rotated_conversations": 1, "rotated_outbox": 1, "rotated_outbound": 1}
        assert retention.rotate_tenant_ciphertexts(sessions, "t-a", limit=1, offset=1) == {
            "rotated_conversations": 0, "rotated_outbox": 0, "rotated_outbound": 0,
        }

        # Drop old key entirely: every ciphertext still decrypts under new_key only.
        final_settings = config.Settings(
            auth_mode="production", encryption_key=new_key, production_principals_json=principals,
        )
        monkeypatch.setattr(crypto, "get_settings", lambda: final_settings)
        with sessions() as session:
            conv = session.get(store.Conversation, "c1")
            assert crypto.decrypt_text(conv.credential) == "secret-cred"
            assert crypto.unseal(conv.pending["payload"]) == {"slot": "morning"}
            assert crypto.unseal(conv.events[0]["transcript_sealed"]) == {"customer": "hello"}
            assert crypto.unseal(session.get(store.Outbox, "op1").payload) == {"slot": "morning"}
            assert crypto.unseal(session.get(store.OutboundMessage, "om1").payload) == {"body": "hi"}
    finally:
        engine.dispose()
