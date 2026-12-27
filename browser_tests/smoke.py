"""Run the local synthetic console in an installed Chromium browser."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from playwright.sync_api import expect, sync_playwright
from browser_tests.interaction_checks import check_interactions

ROOT = Path(__file__).resolve().parent.parent


def run():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        # Isolate settings and persistence from any developer .env or database.
        env = {k: v for k, v in os.environ.items() if k.upper() not in {
            "GEMINI_API_KEY", "GROQ_API_KEY", "GROQ_MODEL", "TMS_BASE_URL",
            "DATABASE_URL", "ENCRYPTION_KEY",
        }}
        env.update({
            "PYTHONPATH": str(ROOT), "DATABASE_URL": "sqlite:///./browser.db",
            "ENCRYPTION_KEY": Fernet.generate_key().decode(), "ENABLE_EVAL_HOOKS": "true",
            "DEMO_LOCAL_TMS": "true", "DEMO_TMS_KEY": "local-demo",
            "OPS_USERNAME": "demo", "OPS_PASSWORD": "browser-demo-only",
        })
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=directory, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
        )
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Local server exited before readiness")
                try:
                    with urllib.request.urlopen(url + "/health/ready", timeout=1):
                        break
                except (OSError, urllib.error.URLError):
                    time.sleep(0.2)
            else:
                raise RuntimeError("Local server readiness timed out")

            with sync_playwright() as playwright:
                channel = os.environ.get("BROWSER_CHANNEL", "msedge")
                browser = playwright.chromium.launch(channel=channel, headless=True,
                    args=["--disable-background-networking"])
                try:
                    page = browser.new_page()
                    # Exercise the voice UI without requesting microphone access.
                    page.add_init_script("""
                      window.SpeechRecognition = class {
                        start() {
                          this.onstart?.();
                          this.results = [[{transcript: "Deliver today morning"}]];
                          setTimeout(() => this.onresult?.(), 10);
                        }
                      };
                    """)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(url + "/ui/")
                    expect(page.locator("#sync")).to_be_disabled()
                    expect(page.locator("#awb")).to_be_disabled()
                    page.locator('.guide-card[data-demo-reason="ADDRESS_ISSUE"]').click()
                    expect(page.locator("#awb")).to_have_value("")
                    expect(page.locator("#status")).to_contain_text("Sign in and sync")
                    page.evaluate("""() => {
                      const rows = [
                        {awb: 'suppressed', reason_code: 'ADDRESS_ISSUE', state: 'QUEUED', suppressed: true},
                        {awb: 'resolved', reason_code: 'ADDRESS_ISSUE', state: 'RESOLVED'},
                        {awb: 'pending', reason_code: 'ADDRESS_ISSUE', state: 'AWAITING_CONFIRMATION'},
                        {awb: 'TENANT-AWB-42', reason_code: 'ADDRESS_ISSUE', state: 'QUEUED'},
                      ];
                      if (demoShipment(rows, 'ADDRESS_ISSUE')?.awb !== 'TENANT-AWB-42'
                          || demoShipment(rows, 'COD_NOT_READY'))
                        throw new Error('Demo guide must use eligible tenant shipments only');
                      if (formatChatMessage('Confirm: {"reason":"Customer confirmed return"}')
                          !== 'Confirm: Return to origin (RTO)')
                        throw new Error('RTO confirmation must format the actual TMS reason');
                    }""")
                    page.evaluate("""async () => {
                      const original = refreshWorkspace;
                      const previousSelection = selectedConversationId;
                      const previousGeneration = workspaceGeneration;
                      let finish;
                      try {
                        refreshWorkspace = () => {
                          ++workspaceGeneration;
                          return new Promise(resolve => { finish = resolve; });
                        };
                        selectedConversationId = 'old-thread';
                        const pending = refreshAndReselect('old-thread');
                        selectedConversationId = 'new-thread';
                        finish([]);
                        await pending;
                        if (selectedConversationId !== 'new-thread')
                          throw new Error('Stale refresh cleared current inspector');
                        selectedConversationId = 'old-thread';
                        const superseded = refreshAndReselect('old-thread');
                        ++workspaceGeneration;
                        finish([]);
                        await superseded;
                        if (selectedConversationId !== 'old-thread')
                          throw new Error('Superseded refresh cleared inspector');
                      } finally {
                        refreshWorkspace = original;
                        selectedConversationId = previousSelection;
                        workspaceGeneration = previousGeneration;
                      }
                    }""")
                    page.locator("#auth-method").select_option("bearer")
                    expect(page.locator("#username")).to_be_disabled()
                    page.locator("#password").fill("synthetic-token")
                    with page.expect_request(lambda request: "/api/ops/" in request.url) as bearer_request:
                        page.get_by_role("button", name="Load queue").click()
                    assert bearer_request.value.headers.get("authorization") == "Bearer synthetic-token"
                    expect(page.locator("#status")).to_contain_text("401")
                    page.locator("#auth-method").select_option("basic")
                    expect(page.locator("#password")).to_have_value("")
                    page.locator("#password").fill("wrong")
                    page.get_by_role("button", name="Load queue").click()
                    expect(page.locator("#status")).to_contain_text("403")
                    expect(page.locator("#sync")).to_be_disabled()
                    page.locator("#password").fill("browser-demo-only")
                    page.get_by_role("button", name="Load queue").click()
                    expect(page.locator("#status")).to_contain_text("conversations")
                    expect(page.locator("#sync")).to_be_enabled()
                    expect(page.locator("#awb")).to_be_enabled()
                    page.get_by_role("button", name="Sync NDRs").click()
                    expect(page.locator("#status")).to_contain_text("Sync")
                    for _ in range(30):
                        page.get_by_role("button", name="Load queue").click()
                        if page.locator("#queue button").count() == 20:
                            break
                        page.wait_for_timeout(200)
                    expect(page.locator("#queue button")).to_have_count(20)
                    page.evaluate("""
                        async () => {
                          const originalFetch = window.fetch;
                          window.fetch = async (...args) => {
                            const response = await originalFetch(...args);
                            if (String(args[0]).includes("search=DEMO0001"))
                              await new Promise(resolve => setTimeout(resolve, 400));
                            return response;
                          };
                          const search = document.getElementById("queue-search");
                          try {
                            search.value = "DEMO0001";
                            const old = refreshWorkspace();
                            search.value = "DEMO0002";
                            await refreshWorkspace();
                            await old;
                            if (loadedRows.length !== 1 || loadedRows[0].awb !== "DEMO0002")
                              throw new Error("Stale queue response replaced current search");
                          } finally {
                            window.fetch = originalFetch;
                            search.value = "";
                            await refreshWorkspace();
                          }
                        }
                    """)

                    def start(awb):
                        page.locator("#awb").fill(awb)
                        page.get_by_role("button", name="Start chat").click()
                        expect(page.locator("#chat p")).to_have_count(1)

                    def say(text, count):
                        page.locator("#message").fill(text)
                        page.get_by_role("button", name="Send", exact=True).click()
                        expect(page.locator("#chat p")).to_have_count(count)

                    day = "tomorrow" if datetime.now(ZoneInfo("Asia/Kolkata")).weekday() == 6 else "today"
                    start("DEMO0001")
                    say(f"Deliver {day} morning", 3)
                    say("Yes, correct", 5)
                    expect(page.locator("#inspector")).to_contain_text("SUCCEEDED")
                    page.get_by_text("Behind the Scenes").click()
                    page.get_by_role("button", name="Refresh outbox status").click()
                    expect(page.locator("#inspector")).to_contain_text("SUCCEEDED")
                    page.get_by_text("Browser voice demo").click()
                    page.get_by_role("button", name="Speak", exact=True).click()
                    expect(page.locator("#voice-status")).to_contain_text("consent")
                    page.locator("#consent").check()
                    page.get_by_role("button", name="Speak", exact=True).click()
                    expect(page.locator("#voice-status")).to_contain_text("unavailable")
                    say("STOP", 7)
                    expect(page.locator("#inspector")).to_contain_text("opt_out")

                    page.get_by_text("Local fault demonstration").click()
                    page.get_by_role("button", name="Simulate wrong slot on next reattempt").click()
                    expect(page.locator("#status")).to_contain_text("wrong_slot")
                    start("DEMO0006")
                    say(f"Deliver {day} morning", 3)
                    say("Yes, correct", 5)
                    expect(page.locator("#inspector")).to_contain_text("NEEDS_REVIEW")
                    page.get_by_role("button", name="Load queue").click()
                    page.locator("#queue button").filter(has_text="DEMO0006").click()
                    page.get_by_role("button", name="Explain decision").click()
                    expect(page.locator("#detail")).to_contain_text("tms_write_discrepancy")
                    page.get_by_role("button", name="Hide explanation").click()
                    expect(page.get_by_role("button", name="Explain decision")).to_be_visible()
                    page.get_by_role("button", name="Reveal transcript").click()
                    expect(page.locator("#detail")).to_contain_text("Yes, correct")
                    page.get_by_role("button", name="Hide transcript").click()
                    expect(page.get_by_role("button", name="Reveal transcript")).to_be_visible()
                    page.get_by_role("button", name="Correct local synthetic booking").click()
                    expect(page.locator("#status")).to_contain_text("corrected")
                    page.get_by_role("button", name="Verify corrected TMS state").click()
                    expect(page.locator("#status")).to_contain_text("Correction verified")
                    page.get_by_text("Brand policy").click()
                    page.get_by_role("button", name="Load policies").click()
                    expect(page.locator("#brands form")).to_have_count(10)
                    page.locator("#brands form").first.locator("select").select_option("friendly")
                    page.locator("#brands form").first.get_by_role("button", name="Save").click()
                    expect(page.locator("#status")).to_contain_text("Brand policy saved")

                    start("DEMO0003")
                    page.get_by_role("button", name="Speak", exact=True).click()
                    expect(page.locator("#message")).to_have_value("Deliver today morning")
                    expect(page.locator("#voice-status")).to_contain_text("Review the transcript")
                    page.get_by_role("button", name="Load queue").click()
                    page.locator("#queue button").filter(has_text="DEMO0003").click()
                    page.get_by_role("button", name="Take over").click()
                    expect(page.locator("#status")).to_contain_text("Takeover active")
                    page.get_by_role("button", name="Speak", exact=True).click()
                    expect(page.locator("#voice-status")).to_contain_text("unavailable")
                    page.get_by_placeholder("Operator reply").fill("Please contact the delivery desk.")
                    page.get_by_role("button", name="Send as operator").click()
                    expect(page.locator("#status")).to_contain_text("Operator reply recorded or queued")
                    page.get_by_role("button", name="Check for operator replies").click()
                    expect(page.locator("#chat")).to_contain_text("Please contact the delivery desk.")
                    page.get_by_role("button", name="Hand back to automation").click()
                    expect(page.locator("#status")).to_contain_text("Handback complete")
                    uncertain_requests = []

                    def pending_reconciliation(route):
                        uncertain_requests.append(route.request.url)
                        route.fulfill(status=503, content_type="application/json",
                                      body='{"detail":"TMS write is waiting for reconciliation"}')

                    page.route("**/api/ops/simulator/*/messages", pending_reconciliation)
                    page.locator("#message").fill("Synthetic uncertain write check")
                    page.get_by_role("button", name="Send", exact=True).click()
                    expect(page.locator("#status")).to_contain_text("Recover pending writes")
                    expect(page.locator("#message")).to_have_value("Synthetic uncertain write check")
                    assert len(uncertain_requests) == 1, "Uncertain writes must not be retried by the UI"
                    page.unroute("**/api/ops/simulator/*/messages", pending_reconciliation)
                    page.evaluate("""async () => {
                      const pending = refreshWorkspace();
                      document.getElementById('queue-search').value = 'sensitive-search';
                      document.getElementById('queue-state').value = 'HUMAN_TAKEOVER';
                      document.getElementById('queue-claim-only').checked = true;
                      window.cancelledSearchRan = false;
                      queueSearchTimer = setTimeout(() => { window.cancelledSearchRan = true; }, 0);
                      signOutBtn.click();
                      await pending;
                      await new Promise(resolve => setTimeout(resolve, 10));
                      if (window.cancelledSearchRan) throw new Error('Sign-out did not cancel pending search');
                    }""")
                    expect(page.locator("#queue-search")).to_have_value("")
                    expect(page.locator("#queue-state")).to_have_value("")
                    expect(page.locator("#queue-claim-only")).not_to_be_checked()
                    expect(page.locator("#detail")).to_be_empty()
                    expect(page.locator("#metrics")).to_be_empty()
                    expect(page.locator("#kpi-grid")).to_be_empty()
                    expect(page.locator("#queue button")).to_have_count(0)
                    check_interactions(page)
                    if errors:
                        raise AssertionError("Browser JavaScript errors: " + repr(errors))
                except Exception:
                    print("Browser errors:", errors, "Status:", page.locator("#status").text_content())
                    raise
                finally:
                    browser.close()
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
    print("Local browser console smoke passed.")


if __name__ == "__main__":
    run()
