"""Verify the deployed model through the authenticated Ops inspector."""
import argparse
import json
import os
import time

import httpx

from backend.config import get_settings
from evals.host_probe import validate_url
from evals.public_helpers import unused_ndr_awbs


def run(origin):
    auth = (os.environ["OPS_USERNAME"], os.environ["OPS_PASSWORD"])
    headers = {"Authorization": "Bearer " + os.environ["DEMO_TMS_KEY"]}
    cases = [("en", "Deliver tomorrow morning"), ("hinglish", "Kal subah delivery karo"),
             ("hi", "कल सुबह डिलीवरी करें"), ("ta", "நாளை காலை டெலிவரி செய்ய")]
    results = []
    with httpx.Client(timeout=90, auth=auth) as app, httpx.Client(timeout=30) as tms:
        listing = tms.get(get_settings().tms_base_url + "/v1/ndr",
                          params={"status": "open", "page": 1, "per_page": 50}, headers=headers)
        listing.raise_for_status()
        rows = listing.json()["data"]
        awbs = unused_ndr_awbs(tms, get_settings().tms_base_url, headers, rows, len(cases))
        for index, (language, text) in enumerate(cases):
            if index:
                time.sleep(7)
            start = app.post(origin + "/api/ops/simulator/start", json={"awb": awbs[index]})
            start.raise_for_status()
            cid = start.json()["conversation_id"]
            response = app.post(origin + f"/api/ops/simulator/{cid}/messages", json={"text": text})
            response.raise_for_status()
            inspector = response.json()["inspector"]
            output = inspector.get("structured_output") or {}
            results.append({"expected_language": language, "provider": inspector.get("provider"),
                            "detected_language": output.get("detected_language")})
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("--execute-live", action="store_true", required=True)
    args = parser.parse_args()
    results = run(validate_url(args.origin))
    print(json.dumps(results, indent=2))
    if not all(row["provider"] == "gemini" and row["detected_language"] == row["expected_language"]
               for row in results):
        raise SystemExit(1)
