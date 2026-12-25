"""Check native speech synthesis on the public console without microphone access."""
import argparse
import json
import os
import time

import httpx
from playwright.sync_api import sync_playwright

from backend.config import get_settings
from evals.host_probe import validate_url


def run(origin):
    settings = get_settings()
    with httpx.Client(timeout=30) as client:
        headers = {"Authorization": "Bearer " + os.environ["DEMO_TMS_KEY"]}
        for attempt in range(4):
            listing = client.get(settings.tms_base_url + "/v1/ndr",
                                 params={"status": "open", "page": 1, "per_page": 50}, headers=headers)
            if listing.status_code < 500 and listing.status_code != 429:
                break
            time.sleep(2 ** attempt)
        listing.raise_for_status()
        awb = listing.json()["data"][0]["awb"]
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("BROWSER_CHANNEL", "chrome"), headless=True)
        try:
            page = browser.new_page()
            page.add_init_script("""
                window.speechEvidence = {available: 'speechSynthesis' in window, started: false, ended: false, error: false};
                if (window.speechSynthesis) {
                  const speak = window.speechSynthesis.speak.bind(window.speechSynthesis);
                  window.speechSynthesis.speak = utterance => {
                    utterance.addEventListener('start', () => window.speechEvidence.started = true);
                    utterance.addEventListener('end', () => window.speechEvidence.ended = true);
                    utterance.addEventListener('error', () => window.speechEvidence.error = true);
                    return speak(utterance);
                  };
                }
            """)
            page.goto(origin + "/ui/", timeout=90000)
            page.locator("#username").fill(os.environ["OPS_USERNAME"])
            page.locator("#password").fill(os.environ["OPS_PASSWORD"])
            page.get_by_role("button", name="Load queue").click()
            page.wait_for_function("document.getElementById('status').textContent.includes('conversations')")
            page.get_by_text("Browser voice demo").click()
            page.locator("#read-aloud").check()
            page.locator("#awb").fill(awb)
            page.get_by_role("button", name="Start chat").click()
            page.wait_for_function("document.querySelectorAll('#chat p').length > 0")
            try:
                page.wait_for_function("window.speechEvidence.ended || window.speechEvidence.error", timeout=15000)
            except Exception:
                pass
            return page.evaluate("window.speechEvidence")
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("--execute-live", action="store_true", required=True)
    args = parser.parse_args()
    evidence = run(validate_url(args.origin))
    print(json.dumps(evidence, indent=2))
    if not evidence["ended"]:
        raise SystemExit(1)
