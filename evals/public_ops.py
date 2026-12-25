"""Validate authenticated Ops using the configured disposable demo tenant."""
import argparse
import json
import os
from datetime import timedelta
from evals.public_helpers import delivery_day, unused_ndr_awbs

import httpx

from backend.config import get_settings
from backend.tms import effect_landed
from evals.host_probe import validate_url


def run(origin):
    auth = (os.environ["OPS_USERNAME"], os.environ["OPS_PASSWORD"])
    key = os.environ["DEMO_TMS_KEY"]
    checks = {}
    with httpx.Client(timeout=90, auth=auth) as app, httpx.Client(timeout=30) as tms:
        base = get_settings().tms_base_url
        headers = {"Authorization": "Bearer " + key}
        listing = tms.get(base + "/v1/ndr", params={"status": "open", "page": 1, "per_page": 50}, headers=headers)
        listing.raise_for_status()
        awb = unused_ndr_awbs(tms, base, headers, listing.json()["data"], 1)[0]

        def request(method, path, **kwargs):
            response = app.request(method, origin + path, **kwargs)
            response.raise_for_status()
            return response.json()

        request("GET", "/api/ops/conversations")
        checks["login"] = True
        start = request("POST", "/api/ops/simulator/start", json={"awb": awb})
        cid = start["conversation_id"]
        path = f"/api/ops/simulator/{cid}/messages"
        today, offset, day = delivery_day()
        proposal = request("POST", path, json={"text": f"Deliver {day} morning"})
        checks["inspector"] = "outbox" in proposal.get("inspector", {})
        checks["provider"] = proposal.get("inspector", {}).get("provider")
        confirmed = request("POST", path, json={"text": "Yes, correct"})
        checks["outbox_succeeded"] = any(
            item["status"].startswith("SUCCEEDED") for item in confirmed["inspector"]["outbox"])
        response = tms.get(base + f"/v1/shipments/{awb}", headers=headers)
        response.raise_for_status()
        checks["reattempt_landed"] = effect_landed(response.json(), "reattempt", {
            "date": (today + timedelta(days=offset)).isoformat(), "slot": "morning"})
        request("POST", path, json={"text": "STOP"})
        response = tms.get(base + f"/v1/shipments/{awb}", headers=headers)
        response.raise_for_status()
        checks["opt_out_landed"] = effect_landed(response.json(), "opt_out", {})
        suppressed = request("POST", path, json={"text": "Deliver tomorrow morning"})
        checks["stop_suppressed"] = not suppressed.get("messages")
        request("POST", "/api/ops/recover")
        checks["recovery_endpoint"] = True
    return checks


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("--execute-live", action="store_true", required=True)
    args = parser.parse_args()
    result = run(validate_url(args.origin))
    print(json.dumps(result, indent=2))
    if any(value is False for value in result.values()) or not result.get("provider"):
        raise SystemExit(1)
