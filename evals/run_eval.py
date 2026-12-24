"""Replay an external pilot JSONL file against the API and an in-process TMS."""
import argparse
import asyncio
import json
import tempfile
from pathlib import Path

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import eval_api
from backend.config import get_settings
from backend.main import app
from backend.mock_tms import MockTMS
from backend.store import Base
from backend.tms import TMSClient


async def run(path: Path, limit: int | None):
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if limit:
        cases = cases[:limit]
    settings = get_settings()
    settings.enable_eval_hooks = True
    settings.encryption_key = Fernet.generate_key().decode()
    shipments = {}
    for case in cases:
        awb = "LOCAL" + str(case["conversation_id"]).replace("-", "")
        shipments[awb] = {"awb": awb, "ndr_id": awb + "NDR", "reason_code": case["reason_code"],
                          "status": "NDR", "payment_mode": "COD", "opted_out": False,
                          "address": {"city": case.get("city", ""), "line1": ""}, "timeline": []}
    mock = MockTMS(shipments)
    original_client = eval_api.TMSClient
    original_session = eval_api.Session
    eval_api.TMSClient = lambda base, key, limiter: TMSClient("https://mock.test", key, limiter, mock.transport())
    counts = {"cases": 0, "action_matches": 0, "errors": 0}
    try:
        with tempfile.TemporaryDirectory() as directory:
            engine = create_engine(f"sqlite:///{Path(directory) / 'eval.db'}", connect_args={"check_same_thread": False})
            Base.metadata.create_all(engine)
            eval_api.Session = sessionmaker(bind=engine, expire_on_commit=False)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as client:
                for case in cases:
                    counts["cases"] += 1
                    awb = "LOCAL" + str(case["conversation_id"]).replace("-", "")
                    try:
                        start = await client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "local-eval"})
                        start.raise_for_status()
                        cid = start.json()["conversation_id"]
                        for turn in case["customer_turns"]:
                            reply = await client.post(f"/api/eval/conversations/{cid}/messages", json={"text": turn})
                            reply.raise_for_status()
                        shipment = mock.shipments[awb]
                        events = {event["event"] for event in shipment["timeline"]}
                        observed = ("opt_out" if shipment["opted_out"] else
                                    "reattempt" if "REATTEMPT_SCHEDULED" in events else
                                    "address_update" if "ADDRESS_UPDATED" in events else
                                    "prepaid" if "PAYMENT_LINK_SENT" in events else
                                    "rto" if "RTO_CONFIRMED" in events else "no_write")
                        expected = case["gold"]["action"]
                        if observed == expected or (observed == "no_write" and expected in {
                            "no_reply", "close_politely", "redirect", "no_promise"
                        }):
                            counts["action_matches"] += 1
                    except (httpx.HTTPError, KeyError, ValueError):
                        counts["errors"] += 1
            engine.dispose()
    finally:
        eval_api.TMSClient = original_client
        eval_api.Session = original_session
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args.fixtures, args.limit)), indent=2))
