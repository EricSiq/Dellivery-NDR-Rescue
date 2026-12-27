from backend import auth, eval_api, ops, store
from test_runtime_integration import _db


def test_queue_filters_across_pages_and_tenants(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch)
    tenant = eval_api.tenant_id("k")
    viewer = auth.Principal(actor_id="viewer", tenant_id=tenant, role="viewer", auth_mode="demo")
    try:
        with sessions.begin() as session:
            for index in range(205):
                session.add(store.Conversation(
                    id=f"case-{index}", tenant_id=tenant, awb=f"AWB-{index}", ndr_id=f"N-{index}",
                    credential=eval_api.cipher().encrypt(b"k").decode(), state="QUEUED",
                    brand="Target" if index == 204 else "Other", reason_code="ADDRESS_ISSUE",
                    suspected_fake_attempt=index == 204, events=[],
                ))
            session.add(store.Conversation(id="foreign", tenant_id="other", awb="AWB-204", ndr_id="N-x",
                                            credential="sealed", state="QUEUED", brand="Secret", events=[]))
        rows = ops.conversations(offset=0, brand="Target", reason="ADDRESS_ISSUE", search="AWB-204",
                                 claim_only=True, principal=viewer)
        assert [row["id"] for row in rows] == ["case-204"]
        assert "Secret" not in ops.queue_filters(viewer)["brands"]
        assert not ops.conversations(offset=0, search="%", principal=viewer)
    finally:
        engine.dispose()


def test_contact_due_at_preserves_utc_timezone(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    engine, sessions, _ = _db(tmp_path, monkeypatch)
    tenant = eval_api.tenant_id("k")
    viewer = auth.Principal(actor_id="viewer", tenant_id=tenant, role="viewer", auth_mode="demo")
    try:
        with sessions.begin() as session:
            session.add(store.Conversation(
                id="tz-case", tenant_id=tenant, awb="AWB-TZ", ndr_id="N-TZ",
                credential=eval_api.cipher().encrypt(b"k").decode(), state="QUEUED",
                brand="Target", reason_code="ADDRESS_ISSUE",
                ndr_at=datetime(2026, 12, 27, 4, 37, tzinfo=timezone.utc), events=[],
            ))
        rows = ops.conversations(offset=0, search=None, principal=viewer)
        assert rows[0]["contact_due_at"] == "2026-12-27T05:07:00+00:00"
    finally:
        engine.dispose()
