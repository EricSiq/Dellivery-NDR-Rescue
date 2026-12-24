"""Verify hosted configuration and persistence with disposable Docker resources."""
import base64
import secrets
import subprocess
import time
from contextlib import closing

import httpx

from evals.container_smoke import docker


def ready(container):
    port = docker("port", container, "8000/tcp").rsplit(":", 1)[1]
    client = httpx.Client(base_url="http://127.0.0.1:" + port, timeout=10)
    for _ in range(60):
        try:
            if client.get("/health/ready").status_code == 200:
                return client
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    client.close()
    raise RuntimeError("Hosted container readiness timed out")


def run(image):
    suffix = secrets.token_hex(6)
    network = postgres = app = None
    password = secrets.token_urlsafe(24)
    key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    pg_name = "ndr-pg-" + suffix
    try:
        network = docker("network", "create", "ndr-net-" + suffix)
        postgres = docker("run", "--rm", "-d", "--network", network, "--name", pg_name,
                          "-e", "POSTGRES_USER=rescue", "-e", "POSTGRES_DB=rescue",
                          "-e", "POSTGRES_PASSWORD=" + password, "postgres:16")
        for _ in range(60):
            check = subprocess.run(["docker", "exec", postgres, "pg_isready", "-U", "rescue", "-d", "rescue"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if check.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("PostgreSQL readiness timed out")

        def start_app():
            url = "postgresql+psycopg://" + "rescue:" + password + "@" + pg_name + ":5432/rescue"
            return docker("run", "--rm", "-d", "--network", network, "-p", "127.0.0.1::8000",
                "-e", "DATABASE_URL=" + url, "-e", "REQUIRE_POSTGRES=true",
                "-e", "ENABLE_EVAL_HOOKS=true", "-e", "DEMO_LOCAL_TMS=true",
                "-e", "DEMO_TMS_KEY=local-demo", "-e", "OPS_USERNAME=demo",
                "-e", "OPS_PASSWORD=local-test", "-e", "ENCRYPTION_KEY=" + key, image)

        app = start_app()
        with closing(ready(app)) as client:
            response = client.post("/api/eval/conversations", json={"awb": "DEMO0001", "tms_api_key": "local-demo"})
            response.raise_for_status()
            cid = response.json()["conversation_id"]
            path = "/api/eval/conversations/" + cid + "/messages"
            day = client.post(path, json={"text": "Deliver tomorrow morning"})
            day.raise_for_status()
            # Use the proposed action only if the next day is available.
            if "confirm" not in day.json()["messages"][0]["text"].lower():
                client.post(path, json={"text": "Deliver today morning"}).raise_for_status()
            client.post(path, json={"text": "Yes, correct"}).raise_for_status()
            rows = client.get("/api/ops/outbox", auth=("demo", "local-test"))
            rows.raise_for_status()
            assert any(row["status"].startswith("SUCCEEDED") for row in rows.json())
        docker("stop", app)
        app = None
        app = start_app()
        with closing(ready(app)) as client:
            rows = client.get("/api/ops/conversations", auth=("demo", "local-test"))
            rows.raise_for_status()
            assert any(row["id"] == cid and row["state"] == "RESOLVED" for row in rows.json())
            client.post(path, json={"text": "Yes, correct"}).raise_for_status()
        print("Hosted PostgreSQL startup and restart persistence passed.")
    finally:
        for container in (app, postgres):
            if container:
                subprocess.run(["docker", "rm", "-f", "-v", container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if network:
            subprocess.run(["docker", "network", "rm", network], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    import sys
    run(sys.argv[1] if len(sys.argv) > 1 else "dellivery-ndr-rescue:local-check")
