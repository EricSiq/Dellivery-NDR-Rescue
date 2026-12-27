"""Opt-in sandbox integration. Creates a disposable tenant and mutates only its shipments."""
import argparse
import asyncio
import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import eval_api
from backend.config import get_settings
from backend.main import app
from backend.store import Base
from backend.tms import RateLimiter, TMSClient, effect_landed


class ForwardTransport(httpx.AsyncBaseTransport):
    def __init__(self, faults):
        self.inner = httpx.AsyncHTTPTransport()
        self.faults = faults

    async def handle_async_request(self, request):
        response = await self.inner.handle_async_request(request)
        if self.faults.get("drop") and request.method == "POST" and response.is_success:
            self.faults["drop"] = False
            await response.aread()
            await response.aclose()
            raise httpx.ReadTimeout("Injected lost acknowledgment", request=request)
        return response

    async def aclose(self):
        await self.inner.aclose()


async def run(smoke=False):
    settings = get_settings()
    base = settings.tms_base_url
    async with httpx.AsyncClient(timeout=30) as http:
        response = await http.post(base + "/v1/sandbox/tenants", json={"name": "NDR rescue disposable integration"})
        response.raise_for_status()
        key = response.json()["api_key"]
    settings.enable_eval_hooks = True
    settings.encryption_key = Fernet.generate_key().decode()
    settings.gemini_api_key = settings.groq_api_key = settings.groq_model = ""
    limiter = RateLimiter()
    faults = {}
    original_client, original_session, original_limiter = eval_api.TMSClient, eval_api.Session, eval_api.limiter
    def client_factory(url, token, limit):
        client = TMSClient(url, token, limit, ForwardTransport(faults))
        client.max_rate_wait = None
        return client
    eval_api.TMSClient = client_factory
    eval_api.limiter = limiter
    verifier = TMSClient(base, key, limiter)
    verifier.max_rate_wait = None
    results = []
    try:
        first = await verifier.request("GET", "/v1/ndr", params={"status": "open", "page": 1, "per_page": 50})
        second = await verifier.request("GET", "/v1/ndr", params={"status": "open", "page": first["next_page"], "per_page": 50})
        rows = first["data"] + second["data"]
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
        offset = next(n for n in (1, 2, 0) if (today + timedelta(days=n)).weekday() != 6)
        day = ["today", "tomorrow", "day after tomorrow"][offset]
        hindi_day = {0: "आज", 1: "कल", 2: "परसों"}[offset]
        tamil_day = {0: "இன்று", 1: "நாளை", 2: "நாளை மறுநாள்"}[offset]
        hinglish_day = {0: "aaj", 1: "kal", 2: "parso"}[offset]
        turns = {
            "reattempt": [f"Deliver {day} morning", f"{hinglish_day} subah delivery karo",
                          f"{hindi_day} सुबह डिलीवरी करें", f"{tamil_day} காலை டெலிவரி செய்ய"],
            "address_update": ["Address: 42 Lake Road, landmark Main Gate, pincode 411021"] * 4,
            "prepaid": ["Can I pay online?", "UPI link bhej do", "क्या मैं ऑनलाइन भुगतान कर सकता हूँ?", "ஆன்லைனில் பணம் செலுத்த விரும்புகிறேன்"],
            "rto": ["I never ordered this. Cancel it.", "Cancel karo", "कृपया वापस भेजें", "திருப்பி அனுப்புங்கள்"],
            "opt_out": ["STOP", "STOP", "बंद करो", "நிறுத்து"],
        }
        with tempfile.TemporaryDirectory() as directory:
            engine = create_engine(f"sqlite:///{Path(directory) / 'integration.db'}")
            Base.metadata.create_all(engine)
            eval_api.Session = sessionmaker(bind=engine, expire_on_commit=False)
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as api:
                    index = 0
                    for action, messages in turns.items():
                        for message in (messages[:1] if smoke else messages):
                            awb = rows[index]["awb"]
                            index += 1
                            before = await verifier.shipment(awb)
                            start = await api.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": key})
                            start.raise_for_status()
                            cid = start.json()["conversation_id"]
                            path = f"/api/eval/conversations/{cid}/messages"
                            if action == "address_update" and (index == 5 or smoke):
                                invalid = await api.post(path, json={"text": "Address: 42 Lake Road, landmark Main Gate, pincode 999999"})
                                invalid.raise_for_status()
                                invalid_text = " ".join(m.get("text", "") for m in invalid.json().get("messages", []))
                                if "invalid" not in invalid_text.lower() and "unserviceable" not in invalid_text.lower():
                                    raise AssertionError("Unserviceable pincode 999999 was not explicitly rejected")
                            reply = await api.post(path, json={"text": message})
                            reply.raise_for_status()
                            if action != "opt_out":
                                faults["drop"] = action == "reattempt" and index == 1
                                confirm = await api.post(path, json={"text": "Yes, correct"})
                                confirm.raise_for_status()
                                await api.post(path, json={"text": "Yes, correct"})
                            else:
                                await api.post(path, json={"text": "STOP"})
                            after = await verifier.shipment(awb)
                            old_events = len(before.get("timeline", []))
                            new_events = len(after.get("timeline", []))
                            if action == "reattempt":
                                landed = effect_landed(after, action, {"date": (today + timedelta(days=offset)).isoformat(), "slot": "morning"})
                            elif action == "address_update":
                                landed = (after.get("address") or {}).get("line1") == "42 Lake Road"
                            else:
                                landed = effect_landed(after, action, {})
                            results.append({"case": index, "action": action, "landed": landed,
                                            "single_event": new_events - old_events == 1})
            finally:
                engine.dispose()
    finally:
        await verifier.close()
        eval_api.TMSClient, eval_api.Session, eval_api.limiter = original_client, original_session, original_limiter
    return {"cases": results, "passed": sum(r["landed"] and r["single_event"] for r in results)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute-live", action="store_true", help="Create and mutate a disposable sandbox tenant")
    parser.add_argument("--smoke", action="store_true", help="Run one case per write type")
    args = parser.parse_args()
    if not args.execute_live:
        parser.error("--execute-live is required")
    result = asyncio.run(run(args.smoke))
    print(json.dumps(result, indent=2))
    if result["passed"] != len(result["cases"]):
        raise SystemExit(1)
