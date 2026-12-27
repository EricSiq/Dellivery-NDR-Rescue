import json

import httpx
import pytest

from backend import llm, messaging, ops, store
from backend.config import get_settings
from backend.rules import classify
from test_runtime_integration import _db


def test_takeover_cancels_queued_automation(tmp_path, monkeypatch):
    engine, sessions, _ = _db(tmp_path, monkeypatch, outbound_messaging_enabled=True)
    try:
        with sessions.begin() as session:
            session.add(store.Conversation(id="c", tenant_id="t", awb="A", ndr_id="N",
                                           credential="unused", events=[]))
        msg = messaging.enqueue_outbound(sessions, tenant_id="t", conversation_id="c",
            channel="local_fake", kind="reply", template_name="ndr_confirmation", body="Confirm")
        ops.take_over_locked("c", "t", "operator")
        assert messaging._claim_outbound(sessions, msg["id"], "worker") is None
        with sessions() as session:
            assert session.get(store.OutboundMessage, msg["id"]).status == "CANCELLED"
    finally:
        engine.dispose()


@pytest.mark.parametrize("extra", [{"unexpected": True}, {"usage": {"provider": "forged"}}])
async def test_schema_failure_retains_usage_without_cooldown(monkeypatch, extra):
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", "synthetic")
    monkeypatch.setattr(settings, "gemini_input_inr_per_million", 1)
    monkeypatch.setattr(settings, "gemini_output_inr_per_million", 1)
    llm.windows.clear()
    llm.token_windows.clear()
    llm.cooldown_until.clear()
    original = httpx.AsyncClient
    body = {"detected_language": "en", "intent": "unknown", "entities": {}, **extra}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": json.dumps(body)}]}}],
        "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20},
    }))
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: original(transport=transport, **kwargs))
    try:
        with pytest.raises(llm.ModelResponseError) as error:
            await llm.extract("delivery", {})
        assert error.value.usage["input_tokens"] == 100
        assert error.value.usage["estimated_inr"] == pytest.approx(0.00012)
        assert not llm.cooldown_until["gemini"]
    finally:
        llm.windows.clear()
        llm.token_windows.clear()
        llm.cooldown_until.clear()


@pytest.mark.parametrize("text", [
    "Deliver do din baad morning", "डिलीवरी दो दिन बाद सुबह",
    "இரண்டு நாட்கள் கழித்து காலை டெலிவரி",
])
def test_grounded_relative_date_variants(text):
    result = classify(text)
    assert result.entities == {"day_offset": 2, "slot": "morning"}
