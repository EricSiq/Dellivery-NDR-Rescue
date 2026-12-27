"""Read-only browser smoke for the deployed demo. Uses local demo credentials."""
import argparse
import os

import httpx
from dotenv import load_dotenv
from playwright.sync_api import expect, sync_playwright

from backend.config import get_settings
from evals.host_probe import validate_url
from evals.public_helpers import delivery_day
from evals.memory_ab import request_with_retries
from browser_tests.interaction_checks import check_interactions


def exercise_demo(page, origin):
    """Use an unused shipment from the configured disposable demo tenant."""
    with httpx.Client(timeout=60) as client:
        auth = (os.environ["OPS_USERNAME"], os.environ["OPS_PASSWORD"])
        queue = client.get(origin + "/api/ops/conversations", auth=auth)
        queue.raise_for_status()
        known = {row["awb"] for row in queue.json()}
        base = get_settings().tms_base_url
        headers = {"Authorization": "Bearer " + os.environ["DEMO_TMS_KEY"]}
        listing = client.get(base + "/v1/ndr", params={"status": "open", "page": 1,
                             "per_page": 50}, headers=headers)
        listing.raise_for_status()
        awb = None
        for row in reversed(listing.json()["data"]):
            candidate = row["awb"]
            if candidate in known:
                continue
            response = request_with_retries(client, "GET", base + "/v1/shipments/" + candidate, headers=headers)
            response.raise_for_status()
            shipment = response.json()
            if shipment.get("status") == "NDR" and not shipment.get("opted_out"):
                awb = candidate
                break
        if not awb:
            raise RuntimeError("No unused disposable demo shipment")
    page.locator("#awb").fill(awb)
    page.get_by_role("button", name="Start chat").click()
    expect(page.locator("#chat p")).to_have_count(1, timeout=120000)

    def say(text, count):
        page.locator("#message").fill(text)
        with page.expect_response(lambda response: "/api/ops/simulator/" in response.url
                                  and response.url.endswith("/messages")
                                  and response.request.method == "POST", timeout=120000) as pending:
            page.get_by_role("button", name="Send", exact=True).click()
        response = pending.value
        if not response.ok:
            raise RuntimeError("Simulator message failed")
        expect(page.locator("#chat p")).to_have_count(count, timeout=120000)
        return response.json()

    _, _, day = delivery_day()
    rejected = say("Do not deliver tomorrow morning. Deliver in eight days.",
                   page.locator("#chat p").count() + 2)
    if rejected.get("inspector", {}).get("state") == "AWAITING_CONFIRMATION":
        raise RuntimeError("Negated timing became confirmable")
    proposal = say("Deliver " + day + " morning", page.locator("#chat p").count() + 2)
    if proposal.get("inspector", {}).get("provider") != "gemini":
        inspector = proposal.get("inspector", {})
        diagnostic = inspector.get("model_error") or {}
        safe_error = {key: diagnostic[key] for key in ("kind", "status", "error_type") if key in diagnostic}
        raise RuntimeError(f"Live model was not used for the proposal: {inspector.get('provider')}; {safe_error}")
    usage = proposal["inspector"].get("structured_output", {}).get("usage", {})
    if not usage.get("model") or not usage.get("prompt_version"):
        raise RuntimeError("Model provenance missing")
    say("Yes, correct", page.locator("#chat p").count() + 2)
    expect(page.locator("#inspector")).to_contain_text("SUCCEEDED", timeout=120000)
    page.get_by_role("button", name="Load queue").click()
    page.locator("#queue-search").fill(awb)
    page.locator("#queue button").filter(has_text=awb).first.click(timeout=120000)
    page.get_by_role("button", name="Take over").click()
    expect(page.locator("#status")).to_contain_text("Takeover active")
    during = say("Please deliver in the evening", page.locator("#chat p").count() + 1)
    if during.get("messages") or during.get("inspector", {}).get("provider"):
        raise RuntimeError("Automation responded during takeover")
    page.get_by_placeholder("Operator reply").fill("Please contact the delivery desk.")
    page.get_by_role("button", name="Send as operator").click()
    expect(page.locator("#status")).to_contain_text("Operator reply recorded or queued")
    page.get_by_role("button", name="Check for operator replies").click()
    expect(page.locator("#chat")).to_contain_text("Please contact the delivery desk.")
    page.get_by_role("button", name="Hand back to automation").click()
    expect(page.locator("#status")).to_contain_text("Handback complete")
    say("STOP", page.locator("#chat p").count() + 2)
    expect(page.locator("#inspector")).to_contain_text("opt_out", timeout=120000)
    silent = say("Deliver tomorrow morning", page.locator("#chat p").count() + 1)
    if silent.get("messages"):
        raise RuntimeError("STOP suppression failed")
    with httpx.Client(timeout=60) as client:
        response = request_with_retries(client, "GET", base + "/v1/shipments/" + awb, headers=headers)
        response.raise_for_status()
        shipment = response.json()
        if not shipment.get("opted_out"):
            raise RuntimeError("TMS opt-out missing")
        if shipment.get("next_attempt", {}).get("slot") != "morning":
            raise RuntimeError("Confirmed TMS slot changed")
    print("Live Gemini proposal, TMS write, takeover silence, operator reply and STOP passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("--execute-live", action="store_true", required=True)
    parser.add_argument("--exercise-demo", action="store_true",
                        help="Mutate an unused shipment in the configured disposable demo tenant")
    args = parser.parse_args()
    origin = validate_url(args.origin)
    load_dotenv(".env.ops.local", override=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(origin + "/ui/", timeout=120000)
            page.locator("#auth-method").select_option("basic")
            page.locator("#username").fill(os.environ["OPS_USERNAME"])
            page.locator("#password").fill(os.environ["OPS_PASSWORD"])
            page.get_by_role("button", name="Load queue").click()
            expect(page.locator("#session-chip")).to_be_visible(timeout=120000)
            expect(page.locator("#metrics")).not_to_be_empty()
            expect(page.locator("#kpi-grid .kpi-card")).to_have_count(12)
            for label in ("Opening generated", "Receipt-confirmed contact", "Median opening time",
                          "Est. ₹ / delivered rescue"):
                expect(page.locator("#kpi-grid .kpi-label").get_by_text(label, exact=True)).to_be_visible()
            expect(page.locator(".guide-card[data-demo-awb]")).to_have_count(0)
            candidate = page.evaluate("() => demoShipment(loadedRows, 'ADDRESS_ISSUE')?.awb || null")
            page.locator('.guide-card[data-demo-reason="ADDRESS_ISSUE"]').click()
            if candidate:
                expect(page.locator("#awb")).to_have_value(candidate)
            else:
                expect(page.locator("#status")).to_contain_text("Sync NDRs")
            queue = page.locator("#queue button")
            if queue.count():
                queue.first.click()
                expect(page.locator("#detail")).not_to_be_empty()
            if args.exercise_demo:
                exercise_demo(page, origin)
            page.locator("#sign-out").click()
            expect(page.locator("#detail")).to_be_empty()
            expect(page.locator("#metrics")).to_be_empty()
            assert len(check_interactions(page)) == 7
            if errors:
                raise RuntimeError("Browser reported JavaScript errors")
            print("Deployed login, queue, inspection, metrics and sign-out passed.")
            print("Seven delayed-response and operator-draft interaction checks passed on deployed assets.")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
