import json
from collections import defaultdict, deque
from types import SimpleNamespace

import httpx
import pytest

from backend import llm
from backend.agent import private_prompt
from backend.config import get_settings
from backend.diagnostics import trace_context
from backend.tms import RateLimiter


async def test_one_call_per_turn_and_next_turn_fallback(monkeypatch):
    settings = get_settings()
    for name, value in {"gemini_api_key": "test", "groq_api_key": "test", "groq_model": "test-model",
                        "groq_input_inr_per_million": 10.0, "groq_output_inr_per_million": 20.0}.items():
        monkeypatch.setattr(settings, name, value)
    llm.windows.clear()
    llm.token_windows.clear()
    llm.cooldown_until.clear()
    calls = []
    real_client = httpx.AsyncClient

    def handle(request):
        calls.append(request)
        if "googleapis" in str(request.url):
            return httpx.Response(429, json={"error": "quota"})
        body = {"detected_language": "en", "intent": "reattempt",
                "entities": {"day_offset": 1, "slot": "morning"}, "reply_text": ""}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(body)}}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 50}})

    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: real_client(
        transport=httpx.MockTransport(handle), **kwargs))
    safe, _ = private_prompt("Deliver tomorrow morning to 42 Lakshmi Road")
    with pytest.raises(ValueError):
        await llm.extract(safe, {})
    assert len(calls) == 1
    result = await llm.extract(safe, {})
    assert len(calls) == 2
    assert result.usage["provider"] == "groq"
    assert result.usage["estimated_inr"] == pytest.approx(0.002)
    assert all(b"Lakshmi" not in call.content and b"42" not in call.content for call in calls)
    llm.windows.clear()
    llm.token_windows.clear()
    llm.cooldown_until.clear()


async def test_rolling_limit_is_per_key_and_bounded():
    limiter = RateLimiter(limit=1)
    await limiter.acquire("one", max_wait=0)
    await limiter.acquire("two", max_wait=0)
    with pytest.raises(httpx.TransportError):
        await limiter.acquire("one", max_wait=0)


async def test_background_requests_leave_interactive_capacity():
    limiter = RateLimiter(limit=8)
    for _ in range(3):
        await limiter.acquire("tenant", max_wait=0, background=True)
    with pytest.raises(httpx.TransportError):
        await limiter.acquire("tenant", max_wait=0, background=True)
    for _ in range(5):
        await limiter.acquire("tenant", max_wait=0)
    with pytest.raises(httpx.TransportError):
        await limiter.acquire("tenant", max_wait=0)


def test_model_token_budget_selects_fallback_and_expires(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(llm, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(llm, "windows", defaultdict(deque))
    monkeypatch.setattr(llm, "token_windows", defaultdict(deque))
    monkeypatch.setattr(llm, "cooldown_until", defaultdict(float))
    settings = SimpleNamespace(gemini_api_key="test", groq_api_key="test", groq_model="test",
                               gemini_rpm=10, groq_rpm=10, gemini_tpm=10, groq_tpm=10)
    assert llm.choose_provider(settings, 6)[0] == "gemini"
    assert llm.choose_provider(settings, 6)[0] == "groq"
    with pytest.raises(ValueError, match="capacity"):
        llm.choose_provider(settings, 6)
    clock[0] = 161
    assert llm.choose_provider(settings, 6)[0] == "gemini"


def test_gemini_cost_includes_thinking_tokens():
    assert llm.usage_counts("gemini", {"promptTokenCount": 100, "candidatesTokenCount": 20,
                                      "thoughtsTokenCount": 30}) == (100, 50)
    assert llm.usage_counts("groq", {"prompt_tokens": 100, "completion_tokens": 20}) == (100, 20)


async def test_model_language_respects_romanized_hindi(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", "test")
    monkeypatch.setattr(settings, "groq_api_key", "")
    llm.windows.clear()
    llm.token_windows.clear()
    llm.cooldown_until.clear()
    body = {"detected_language": "hi", "intent": "reattempt", "entities": {}, "reply_text": ""}
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": json.dumps(body)}]}}]}))
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs))
    try:
        safe, _ = private_prompt("Kya aap wapas bhej sakte hain?")
        extracted = await llm.extract(safe, {"deterministic_language": "hinglish"})
        assert extracted.detected_language == "hinglish"
        assert extracted.usage["model_detected_language"] == "hi"
    finally:
        llm.windows.clear()
        llm.token_windows.clear()
        llm.cooldown_until.clear()


async def test_invalid_model_output_does_not_cool_down_provider(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", "test")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(llm, "windows", defaultdict(deque))
    monkeypatch.setattr(llm, "token_windows", defaultdict(deque))
    monkeypatch.setattr(llm, "cooldown_until", defaultdict(float))
    body = {"detected_language": "en", "intent": "reattempt", "entities": {"day_offset": 5}}
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": json.dumps(body)}]}}]}))
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs))
    with pytest.raises(ValueError):
        await llm.extract("delivery", {})
    assert llm.cooldown_until["gemini"] == 0


@pytest.mark.parametrize("provider", ["gemini", "groq"])
async def test_provider_request_separates_instructions_from_masked_customer(monkeypatch, provider):
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", "test" if provider == "gemini" else "")
    monkeypatch.setattr(settings, "groq_api_key", "test" if provider == "groq" else "")
    monkeypatch.setattr(settings, "groq_model", "test-model")
    monkeypatch.setattr(llm, "windows", defaultdict(deque))
    monkeypatch.setattr(llm, "token_windows", defaultdict(deque))
    monkeypatch.setattr(llm, "cooldown_until", defaultdict(float))
    captured = []
    body = {"detected_language": "en", "intent": "address_update", "entities": {}}
    def respond(request):
        captured.append(json.loads(request.content))
        if provider == "gemini":
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(body)}]}}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(body)}}]})
    real_client = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: real_client(
        transport=httpx.MockTransport(respond), **kwargs))
    masked, _ = private_prompt("address 42 Lakshmi Road")
    result = await llm.extract(masked, {"deterministic_language": "en"})
    payload = captured[0]
    if provider == "gemini":
        system = payload["systemInstruction"]["parts"][0]["text"]
        user = payload["contents"][0]["parts"][0]["text"]
        assert payload["generationConfig"]["temperature"] == 0
        assert "reply_text" not in payload["generationConfig"]["responseSchema"]["properties"]
    else:
        system, user = (part["content"] for part in payload["messages"])
        assert payload["temperature"] == 0
        assert "day_offset" in system
    assert "PRIVATE" in user and "Lakshmi" not in user
    assert "deterministic_language" not in user
    assert "Never invent values" in system
    assert result.usage["prompt_version"] == llm.PROMPT_VERSION


async def test_inspector_masks_model_generated_private_fields(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "gemini_api_key", "test")
    monkeypatch.setattr(settings, "gemini_rpm", 12)
    monkeypatch.setattr(settings, "gemini_tpm", 30000)
    llm.windows.clear()
    llm.token_windows.clear()
    llm.cooldown_until.clear()
    body = {"detected_language": "en", "intent": "address_update",
            "entities": {"line1": "42 Lakshmi Road", "city": "Pune", "pincode": "411021"},
            "reply_text": "Contact person@example.com"}
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"text": json.dumps(body)}]}}]}))
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs))
    diagnostics = {}
    token = trace_context.set(diagnostics)
    try:
        result = await llm.extract("address update", {})
    finally:
        trace_context.reset(token)
        llm.windows.clear()
        llm.token_windows.clear()
        llm.cooldown_until.clear()
    assert result.entities["city"] == "Pune"
    rendered = json.dumps(diagnostics)
    assert all(value not in rendered for value in ("Lakshmi", "Pune", "411021", "person@example.com"))
