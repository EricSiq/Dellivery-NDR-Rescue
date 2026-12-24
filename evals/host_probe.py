"""Measure an authorized deployment without printing credentials or response bodies."""
import argparse
import json
import os
import re
import time
from urllib.parse import urlsplit

import httpx


def validate_url(value):
    parsed = urlsplit(value)
    if (not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in ("", "/")):
        raise ValueError("Use a service origin without credentials, path, query or fragment")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}):
        raise ValueError("Use HTTPS except for localhost")
    return value.rstrip("/")


def measure(client, method, path, **kwargs):
    start = time.monotonic()
    response = client.request(method, path, **kwargs)
    elapsed = round((time.monotonic() - start) * 1000, 1)
    response.raise_for_status()
    return response.json(), elapsed


def probe(client, expected_revision=None, awb=None, key=None, eval_first=False):
    def start_eval():
        if not key:
            raise ValueError("PROBE_TMS_KEY is required for the eval probe")
        started, elapsed = measure(client, "POST", "/api/eval/conversations",
                                   json={"awb": awb, "tms_api_key": key})
        if not started.get("conversation_id") or not isinstance(started.get("messages"), list):
            raise ValueError("Eval response was unexpected")
        return elapsed

    if eval_first and not awb:
        raise ValueError("An AWB is required for the first-request eval probe")
    first_eval_ms = start_eval() if eval_first else None
    ready, cold_ms = measure(client, "GET", "/health/ready")
    if ready.get("status") != "ready":
        raise ValueError("Readiness response was unexpected")
    revision = ready.get("revision")
    if expected_revision and (not revision or not revision.lower().startswith(expected_revision.lower())):
        raise ValueError("Deployed revision does not match")
    warm, warm_ms = measure(client, "GET", "/health/ready")
    if warm.get("status") != "ready":
        raise ValueError("Warm readiness response was unexpected")
    result = {"first_ready_ms": cold_ms, "warm_ready_ms": warm_ms, "revision": revision}
    if first_eval_ms is not None:
        result["first_eval_ms"] = first_eval_ms
    if awb:
        result["warm_eval_ms"] = start_eval()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("--idle-seconds", type=int, default=0)
    parser.add_argument("--expect-revision")
    parser.add_argument("--awb", help="Explicitly create a sandbox eval conversation using PROBE_TMS_KEY")
    parser.add_argument("--eval-first", action="store_true", help="Create an eval conversation before health checks to measure wake latency")
    args = parser.parse_args()
    try:
        origin = validate_url(args.origin)
        if args.idle_seconds < 0 or (args.expect_revision and not re.fullmatch(r"[0-9a-fA-F]{7,40}", args.expect_revision)):
            raise ValueError("Invalid idle duration or revision")
        key = os.environ.get("PROBE_TMS_KEY") if args.awb else None
        if args.awb and not key:
            raise ValueError("PROBE_TMS_KEY is required for the eval probe")
        if args.eval_first and not args.awb:
            raise ValueError("--eval-first requires --awb")
        time.sleep(args.idle_seconds)
        with httpx.Client(base_url=origin, timeout=90, follow_redirects=False) as client:
            print(json.dumps(probe(client, args.expect_revision, args.awb, key, args.eval_first), indent=2))
    except (httpx.HTTPError, ValueError, TypeError):
        raise SystemExit("Host probe failed. Check the origin, readiness, revision and sandbox configuration.") from None


if __name__ == "__main__":
    main()
