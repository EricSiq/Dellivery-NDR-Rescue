"""Smoke-test a locally built image with a disposable synthetic container."""
import base64
import json
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from evals.host_probe import probe


def docker(*args):
    result = subprocess.run(["docker", *args], text=True, capture_output=True)
    if result.returncode:
        # Arguments can contain ephemeral credentials.
        raise RuntimeError("Docker command failed: " + args[0])
    return result.stdout.strip()


def run(image):
    key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    container = docker("run", "--rm", "-d", "-p", "127.0.0.1::8000",
        "-e", "ENABLE_EVAL_HOOKS=true", "-e", "DEMO_LOCAL_TMS=true",
        "-e", "DEMO_TMS_KEY=local-demo", "-e", "OPS_USERNAME=demo",
        "-e", "OPS_PASSWORD=local-test", "-e", "APP_REVISION=abcdef1234567",
        "-e", "ENCRYPTION_KEY=" + key, image)
    try:
        port = docker("port", container, "8000/tcp").rsplit(":", 1)[1]
        base = "http://127.0.0.1:" + port

        def request(path, body=None, auth=False):
            headers = {"Content-Type": "application/json"}
            if auth:
                headers["Authorization"] = "Basic " + base64.b64encode(b"demo:local-test").decode()
            data = json.dumps(body).encode() if body is not None else None
            with urllib.request.urlopen(urllib.request.Request(base + path, data=data, headers=headers), timeout=10) as response:
                content = response.read()
                return json.loads(content) if "application/json" in response.headers.get("Content-Type", "") else content

        for _ in range(60):
            try:
                if request("/health/ready")["status"] == "ready":
                    break
            except (OSError, urllib.error.URLError):
                time.sleep(0.5)
        else:
            raise RuntimeError("Container readiness timed out")
        assert b"Dellivery" in request("/ui/")
        assert isinstance(request("/api/ops/conversations", auth=True), list)
        assert request("/api/ops/eval-summary", auth=True).get("available") is True
        started = request("/api/eval/conversations", {"awb": "DEMO0001", "tms_api_key": "local-demo"})
        path = "/api/eval/conversations/" + started["conversation_id"] + "/messages"
        day = "tomorrow" if datetime.now(ZoneInfo("Asia/Kolkata")).weekday() == 6 else "today"
        assert request(path, {"text": f"Deliver {day} morning"})["messages"]
        assert request(path, {"text": "Yes, correct"})["messages"]
        assert any(row["action"] == "reattempt" and row["status"].startswith("SUCCEEDED")
                   for row in request("/api/ops/outbox", auth=True))
        with httpx.Client(base_url=base, timeout=10) as client:
            measured = probe(client, "abcdef1", "DEMO0002", "local-demo", eval_first=True)
            assert "first_eval_ms" in measured and "warm_eval_ms" in measured
    finally:
        docker("stop", container)
    print("Container readiness, UI, Ops and synthetic write passed.")


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "dellivery-ndr-rescue:local-check")
