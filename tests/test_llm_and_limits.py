import json

import httpx
import pytest

from backend import llm
from backend.agent import private_prompt
from backend.config import get_settings
from backend.tms import RateLimiter


async def test_one_call_per_turn_and_next_turn_fallback(monkeypatch):
    settings = get_settings()
    for name, value in {"gemini_api_key": "test", "groq_api_key": "test", "groq_model": "test-model",
                        "groq_input_inr_per_million": 10.0, "groq_output_inr_per_million": 20.0}.items():
        monkeypatch.setattr(settings, name, value)
    llm.windows.clear()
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
