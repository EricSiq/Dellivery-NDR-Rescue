"""Exercise separate production-mode web and worker containers with synthetic data."""
import hashlib
import json
import secrets
import subprocess
import sys
import time

from cryptography.fernet import Fernet

from evals.container_smoke import docker
from evals.hosted_smoke import ready


def run(image):
    suffix = secrets.token_hex(6)
    network = "ndr-split-" + suffix
    database = "ndr-db-" + suffix
    token = secrets.token_urlsafe(32)
    password = secrets.token_urlsafe(24)
    principals = json.dumps([{
        "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
        "tenant_id": "synthetic", "actor_id": "test-admin", "role": "admin",
    }])
    common = [
        "-e", "DATABASE_URL=postgresql+psycopg://rescue:" + password + "@" + database + ":5432/rescue",
        "-e", "REQUIRE_POSTGRES=true", "-e", "COORDINATOR_MODE=database",
        "-e", "AUTH_MODE=production", "-e", "ENABLE_EVAL_HOOKS=false",
        "-e", "OUTBOUND_MESSAGING_ENABLED=false", "-e", "DEMO_LOCAL_TMS=false",
        "-e", "ENCRYPTION_KEY=" + Fernet.generate_key().decode(),
        "-e", "PRODUCTION_PRINCIPALS_JSON=" + principals,
    ]
    containers = []
    network_created = False
    client = None
    try:
        docker("network", "create", network)
        network_created = True
        pg = docker("run", "--rm", "-d", "--network", network, "--name", database,
                    "-e", "POSTGRES_USER=rescue", "-e", "POSTGRES_DB=rescue",
                    "-e", "POSTGRES_PASSWORD=" + password, "postgres:16")
        containers.append(pg)
        for _ in range(60):
            check = subprocess.run(["docker", "exec", pg, "pg_isready", "-U", "rescue", "-d", "rescue"],
                                   capture_output=True)
            if check.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("PostgreSQL readiness timed out")

        web = docker("run", "--rm", "-d", "--network", network, "-p", "127.0.0.1::8000",
                     *common, "-e", "PROCESS_ROLE=web", image)
        containers.append(web)
        client = ready(web)
        client.headers["Authorization"] = "Bearer " + token
        assert client.get("/api/ops/conversations").status_code == 200
        assert client.post("/api/eval/conversations", json={
            "awb": "SYNTHETIC", "tms_api_key": "unused",
        }).status_code == 404

        # Seed a synthetic overdue conversation without a provider or external TMS.
        seed = (
            "from datetime import datetime,timedelta,timezone;"
            "from backend.store import Session,Conversation;"
            "s=Session();s.add(Conversation(id='split-test',tenant_id='synthetic',"
            "awb='SYNTHETIC',ndr_id='ndr-test',credential='unused',"
            "state='AWAITING_CUSTOMER',events=[],created_at=datetime.now(timezone.utc)-timedelta(minutes=31)));"
            "s.commit();s.close()"
        )
        docker("exec", web, ".venv/bin/python", "-c", seed)

        def row():
            response = client.get("/api/ops/conversations")
            response.raise_for_status()
            return next(item for item in response.json() if item["id"] == "split-test")

        assert row()["state"] == "AWAITING_CUSTOMER"

        def start_worker():
            worker = docker("run", "--rm", "-d", "--network", network, *common,
                            "-e", "PROCESS_ROLE=worker", image, ".venv/bin/python", "-m", "backend.worker")
            containers.append(worker)
            return worker

        worker = start_worker()
        for _ in range(80):
            current = row()
            health = client.get("/api/ops/health/workers")
            health.raise_for_status()
            if current["state"] == "HUMAN_TAKEOVER" and any(
                w["role"] == "sweep" and w["status"] == "ok" for w in health.json()["workers"]
            ):
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Worker did not process the overdue conversation")
        assert sum(e["type"] == "reminder" for e in current["events"]) == 1
        assert sum(e["type"] == "silence_handoff" for e in current["events"]) == 1
        docker("stop", worker)
        worker = start_worker()
        for _ in range(60):
            health = client.get("/api/ops/health/workers").json()["workers"]
            if sum(w["role"] == "sweep" for w in health) >= 2:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Restarted worker did not report a heartbeat")
        assert row()["events"] == current["events"]
        print("Split web/worker production-mode smoke and restart persistence passed.")
    finally:
        if client:
            client.close()
        for container in reversed(containers):
            subprocess.run(["docker", "rm", "-f", "-v", container], capture_output=True)
        if network_created:
            subprocess.run(["docker", "network", "rm", network], capture_output=True)


if __name__ == "__main__":
    run(sys.argv[1])
