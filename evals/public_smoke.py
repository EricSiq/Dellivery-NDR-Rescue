"""Exercise the public app against a newly created disposable TMS tenant."""
import argparse
import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from backend.config import get_settings
from backend.tms import effect_landed
from evals.host_probe import validate_url


def run(origin):
    settings = get_settings()
    checks = {}
    with httpx.Client(timeout=90, follow_redirects=True) as app, httpx.Client(
        base_url=settings.tms_base_url, timeout=30
    ) as tms:
        root = app.get(origin + "/")
        checks["frontend"] = root.is_success and "/ui/" in str(root.url)
        ready = app.get(origin + "/health/ready")
        ready.raise_for_status()
        checks["ready"] = ready.json().get("status") == "ready"
        tenant = tms.post("/v1/sandbox/tenants", json={"name": "Public NDR smoke"})
        tenant.raise_for_status()
        headers = {"Authorization": "Bearer " + tenant.json()["api_key"]}
        listing = tms.get("/v1/ndr", params={"status": "open", "page": 1, "per_page": 50}, headers=headers)
        listing.raise_for_status()
        awb = listing.json()["data"][0]["awb"]

        def shipment():
            response = tms.get(f"/v1/shipments/{awb}", headers=headers)
            response.raise_for_status()
            return response.json()

        start = app.post(origin + "/api/eval/conversations",
                         json={"awb": awb, "tms_api_key": tenant.json()["api_key"]})
        start.raise_for_status()
        cid = start.json()["conversation_id"]
        checks["eval_start"] = isinstance(start.json().get("messages"), list)

        def message(value):
            response = app.post(origin + f"/api/eval/conversations/{cid}/messages", json={"text": value})
            response.raise_for_status()
            return response.json()

        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
        offset = next(n for n in (1, 2, 0) if (today + timedelta(days=n)).weekday() != 6)
        day = {0: "today", 1: "tomorrow", 2: "in two days"}[offset]
        before = shipment()
        message(f"Deliver {day} morning")
        message("Yes, correct")
        after = shipment()
        checks["reattempt_landed"] = effect_landed(after, "reattempt", {
            "date": (today + timedelta(days=offset)).isoformat(), "slot": "morning"})
        message("Yes, correct")
        repeated = shipment()
        checks["single_write"] = len(repeated.get("timeline", [])) == len(after.get("timeline", []))
        message("STOP")
        stopped = shipment()
        checks["opt_out_landed"] = effect_landed(stopped, "opt_out", {})
        message("Deliver tomorrow morning")
        suppressed = shipment()
        checks["stop_suppressed"] = len(suppressed.get("timeline", [])) == len(stopped.get("timeline", []))
        checks["initial_state_read"] = bool(before)

        username, password = os.getenv("PROBE_OPS_USERNAME"), os.getenv("PROBE_OPS_PASSWORD")
        if username and password:
            auth = (username, password)
            checks["ops_login"] = app.get(origin + "/api/ops/conversations", auth=auth).is_success
            recovery = app.post(origin + "/api/ops/recover", auth=auth)
            checks["recovery_endpoint"] = recovery.is_success
        else:
            checks["ops_login"] = None
            checks["recovery_endpoint"] = None
    return checks


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("--execute-live", action="store_true", required=True)
    args = parser.parse_args()
    results = run(validate_url(args.origin))
    print(json.dumps(results, indent=2))
    if any(value is False for value in results.values()):
        raise SystemExit(1)
