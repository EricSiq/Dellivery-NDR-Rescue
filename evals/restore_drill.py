"""Exercise backup and deletion replay in a disposable local PostgreSQL container."""
import argparse
import json
import secrets
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from backend import crypto, migrations, retention
from backend.config import get_settings
from backend.messaging import suppress_recipient
from backend.store import Conversation, DeletionRequest, Outbox, RecipientSuppression


def docker(*args, stdin=None, stdout=subprocess.PIPE):
    result = subprocess.run(["docker", *args], stdin=stdin, stdout=stdout, stderr=subprocess.PIPE)
    if result.returncode:
        raise RuntimeError(f"Docker {args[0]} failed with exit code {result.returncode}")
    return result.stdout


def run():
    name = "ndr-restore-" + uuid.uuid4().hex[:12]
    password = secrets.token_urlsafe(24)
    settings = get_settings()
    old_key = settings.encryption_key
    settings.encryption_key = Fernet.generate_key().decode()
    started = False
    engines = []
    try:
        docker("run", "--pull=never", "--rm", "-d", "--name", name,
               "-e", "POSTGRES_USER=drill", "-e", f"POSTGRES_PASSWORD={password}",
               "-p", "127.0.0.1::5432", "postgres:16-alpine")
        started = True
        port = docker("port", name, "5432").decode().strip().rsplit(":", 1)[1]
        for _ in range(60):
            try:
                docker("exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "drill")
                break
            except RuntimeError:
                time.sleep(1)
        else:
            raise RuntimeError("Disposable PostgreSQL did not become ready")
        for db in ("drill_source", "drill_restore"):
            docker("exec", name, "createdb", "-U", "drill", db)
            engines.append(create_engine(URL.create("postgresql+psycopg", username="drill",
                password=password, host="127.0.0.1", port=int(port), database=db)))
        source, restored = engines
        migrations.upgrade(source)
        src = sessionmaker(source, expire_on_commit=False)
        dst = sessionmaker(restored, expire_on_commit=False)
        tenant, cid = "synthetic-tenant", "synthetic-conversation"
        with src.begin() as session:
            session.add(Conversation(id=cid, tenant_id=tenant, awb="SYNTHETIC-AWB",
                ndr_id="synthetic-ndr", credential=crypto.encrypt_text("synthetic-key"),
                events=[{"type": "turn", "transcript_sealed": crypto.seal({"customer": "synthetic"})}]))
            session.add(Outbox(key="synthetic-operation", conversation_id=cid, action="reattempt",
                               payload=crypto.seal({"slot": "morning"}), status="NEEDS_REVIEW"))
        with tempfile.TemporaryDirectory(prefix="ndr-restore-") as directory:
            backup = Path(directory) / "snapshot.dump"
            with backup.open("wb") as output:
                docker("exec", name, "pg_dump", "-U", "drill", "-Fc", "drill_source", stdout=output)
            # Changes after the snapshot must be replayed from an independent ledger.
            deletion = retention.execute_deletion_request(src, tenant, cid, "drill-operator")
            if deletion["status"] != "COMPLETED":
                raise AssertionError("Synthetic deletion did not complete")
            with src.begin() as session:
                suppress_recipient(session, tenant, "whatsapp", "919876543210")
            with src() as session:
                targets = list(session.scalars(select(DeletionRequest.target_id).where(
                    DeletionRequest.tenant_id == tenant, DeletionRequest.status == "COMPLETED")))
                suppressions = list(session.scalars(select(RecipientSuppression).where(
                    RecipientSuppression.tenant_id == tenant)))
                suppression_keys = [(r.channel, r.sender_id) for r in suppressions]
            restore_started = time.monotonic()
            with backup.open("rb") as input_file:
                docker("exec", "-i", name, "pg_restore", "--exit-on-error", "-U", "drill",
                       "-d", "drill_restore", stdin=input_file)
            with dst() as session:
                if "transcript_sealed" not in session.get(Conversation, cid).events[0]:
                    raise AssertionError("Snapshot fixture missing")
            for target in targets:
                retention.execute_deletion_request(dst, tenant, target, "restore-replay")
            with dst.begin() as session:
                for channel, sender in suppression_keys:
                    if session.get(RecipientSuppression, (tenant, channel, sender)) is None:
                        session.add(RecipientSuppression(tenant_id=tenant, channel=channel, sender_id=sender))
            with dst() as session:
                conv = session.get(Conversation, cid)
                op = session.get(Outbox, "synthetic-operation")
                assert "transcript_sealed" not in conv.events[0]
                assert op and op.status == "NEEDS_REVIEW" and op.key == "synthetic-operation"
                assert all(session.get(RecipientSuppression, (tenant, channel, sender))
                           for channel, sender in suppression_keys)
                session.execute(text("SELECT 1"))
            return {"status": "passed", "environment": "disposable local PostgreSQL",
                    "deletions_replayed": len(targets), "suppressions_replayed": len(suppression_keys),
                    "unresolved_operation_preserved": True,
                    "restore_and_replay_seconds": round(time.monotonic() - restore_started, 3)}
    finally:
        for engine in engines:
            engine.dispose()
        settings.encryption_key = old_key
        if started:
            docker("stop", name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute-local", action="store_true", required=True,
                        help="Create and remove a disposable local Docker container")
    parser.parse_args()
    print(json.dumps(run(), indent=2))
