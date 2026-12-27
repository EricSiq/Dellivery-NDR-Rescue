"""Opt-in read-only TMS outcome refresh through the live client's console."""
import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv
import httpx
from playwright.sync_api import expect, sync_playwright

from evals.host_probe import validate_url


def run(origin, output):
    load_dotenv(".env.ops.local", override=True)
    auth = (os.environ["OPS_USERNAME"], os.environ["OPS_PASSWORD"])
    report = {"scope": "on-demand observed-outcome refresh; no shipment writes or model calls"}
    with sync_playwright() as p, httpx.Client(timeout=60, auth=auth) as client:
        response = client.get(origin + "/health/ready")
        response.raise_for_status()
        report["revision"] = response.json()["revision"]
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(origin + "/ui/", timeout=120000)
            page.locator("#username").fill(auth[0])
            page.locator("#password").fill(auth[1])
            page.get_by_role("button", name="Load queue").click()
            expect(page.locator("#session-chip")).to_be_visible(timeout=120000)
            expect(page.locator("#metrics")).not_to_be_empty()
            with page.expect_response(lambda r: r.url.endswith("/api/ops/refresh-outcomes")
                                      and r.request.method == "POST") as started:
                page.get_by_role("button", name="Refresh delivery outcomes").click()
            assert started.value.ok, "Outcome refresh did not start"
            expect(page.locator("#status")).to_contain_text("Outcome refresh complete", timeout=240000)
            progress = client.get(origin + "/api/ops/refresh-outcomes")
            progress.raise_for_status()
            report["refresh"] = progress.json()
            assert report["refresh"]["state"] == "complete" and report["refresh"]["checked"] > 0
            # Refresh the page metrics explicitly to compare the UI with the same API snapshot.
            page.get_by_role("button", name="Load queue").click()
            expect(page.locator("#metrics")).to_contain_text('"observed_rto_confirmed"')
            metrics = client.get(origin + "/api/ops/metrics")
            metrics.raise_for_status()
            m = metrics.json()
            assert m["observed_rto_confirmed"] >= 1, "Confirmed Tamil return missing from observed metrics"
            if not m["scheduled_with_terminal_outcome"]:
                assert m["observed_scheduled_delivery_rate"] is None, "Pending outcomes became a delivery rate"
            assert m["estimated_inr_per_delivered_rescue"] is not None or m["delivered_rescue_cost_reason"]
            rto_card = page.locator("#kpi-grid .kpi-card").filter(has=page.get_by_text("RTO confirmed", exact=True))
            expect(rto_card.locator(".kpi-value")).to_have_text(str(m["observed_rto_confirmed"]))
            report["metrics"] = {k: m[k] for k in ("scheduled", "observed_rto_confirmed",
                "observed_delivered_rescues", "scheduled_with_terminal_outcome",
                "receipt_contacted_shipments", "estimated_inr_per_delivered_rescue",
                "delivered_rescue_cost_reason")}
            assert not errors, "Browser JavaScript errors"
            page.locator("#sign-out").click()
            expect(page.locator("#metrics")).to_be_empty()
            report["passed"] = True
        finally:
            browser.close()
            report.setdefault("passed", False)
            report["browser_error_count"] = len(errors)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Client outcome refresh and observed RTO/estimate dashboard checks passed.", flush=True)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("--execute-live", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(validate_url(args.origin), args.output)
