"""Measure model-assisted synthetic scheduled reattempts using a local TMS."""
import argparse
import asyncio
import json
from datetime import date

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend import eval_api
from backend.clock import fixed_date
from backend.config import get_settings
from backend.main import app
from backend.mock_tms import MockTMS
from backend.store import Base, Conversation
from backend.tms import RateLimiter, TMSClient, effect_landed
from evals.run_eval import cost_summary


async def run(delay):
    settings = get_settings()
    if not settings.gemini_api_key or any(value is None for value in (
        settings.gemini_input_inr_per_million, settings.gemini_output_inr_per_million,
        settings.chat_message_cost_inr, settings.pilot_fixed_cost_inr
    )):
        raise ValueError("Configure Gemini and all INR cost allocations first")
    settings.enable_eval_hooks = True
    settings.encryption_key = Fernet.generate_key().decode()
    settings.groq_api_key = ""
    texts = ["Deliver tomorrow morning", "Kal subah delivery karo",
             "कल सुबह डिलीवरी करें", "நாளை காலை டெலிவரி செய்ய"]
    mock = MockTMS({f"COST{i}": {
        "awb": f"COST{i}", "ndr_id": f"NDR{i}", "reason_code": "CUSTOMER_NOT_REACHABLE",
        "status": "NDR", "payment_mode": "COD", "opted_out": False, "timeline": [],
        "customer": {"preferred_language": lang}, "address": {"city": "Pune"}
    } for i, lang in enumerate(("en", "hinglish", "hi", "ta"))})
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    old = eval_api.TMSClient, eval_api.Session, eval_api.limiter
    eval_api.TMSClient = lambda base, key, limiter: TMSClient("https://mock.test", key, limiter, mock.transport())
    eval_api.Session = sessionmaker(bind=engine, expire_on_commit=False)
    eval_api.limiter = RateLimiter(limit=1000)
    scheduled = messages = priced = unpriced = 0
    cost = 0.0
    try:
        with fixed_date(date(2026, 12, 21)):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as client:
                for i, text in enumerate(texts):
                    if i:
                        await asyncio.sleep(delay)
                    awb = f"COST{i}"
                    start = await client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "cost"})
                    start.raise_for_status()
                    cid = start.json()["conversation_id"]
                    messages += len(start.json()["messages"])
                    for turn in (text, "Yes, correct"):
                        response = await client.post(f"/api/eval/conversations/{cid}/messages", json={"text": turn})
                        response.raise_for_status()
                        messages += len(response.json()["messages"])
                    scheduled += effect_landed(mock.shipments[awb], "reattempt", {
                        "date": "2026-12-22", "slot": "morning"})
                    with eval_api.Session() as session:
                        for event in session.get(Conversation, cid).events:
                            usage = event.get("usage") or {}
                            if usage.get("provider") and usage.get("provider") != "local safety":
                                if usage.get("estimated_inr") is None:
                                    unpriced += 1
                                else:
                                    priced += 1
                                    cost += usage["estimated_inr"]
    finally:
        eval_api.TMSClient, eval_api.Session, eval_api.limiter = old
        engine.dispose()
    return cost_summary(priced, unpriced, cost, messages, scheduled, settings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-live", action="store_true", required=True)
    args = parser.parse_args()
    try:
        result = asyncio.run(run(7))
    except ValueError as error:
        raise SystemExit(str(error)) from None
    print(json.dumps(result, indent=2))
    if result["scheduled_reattempts"] != 4 or result["estimated_total_inr"] is None:
        raise SystemExit(1)
