"""Replay an external pilot JSONL file against the API and an in-process TMS."""
import argparse
import asyncio
import json
import hashlib
import os
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import httpx
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend import eval_api
from backend.config import get_settings
from backend.main import app
from backend.mock_tms import MockTMS
from backend.store import Base
from backend.tms import RateLimiter, TMSClient
from backend.agent import script_language
from backend.clock import fixed_date
from backend import reminders
from evals.scoring import score


def cost_summary(priced_turns, unpriced_turns, model_cost, message_count, scheduled, settings):
    model_configured = bool(settings.gemini_api_key or (settings.groq_api_key and settings.groq_model))
    model = model_cost if not unpriced_turns and (priced_turns or not model_configured) else None
    chat = message_count * settings.chat_message_cost_inr if settings.chat_message_cost_inr is not None else None
    variable = model + chat if model is not None and chat is not None else None
    fixed = settings.pilot_fixed_cost_inr
    total = variable + fixed if variable is not None and fixed is not None else None
    return {"priced_model_turns": priced_turns, "unpriced_model_turns": unpriced_turns,
            "outbound_messages": message_count, "scheduled_reattempts": scheduled,
            "estimated_model_inr": model, "estimated_chat_inr": chat,
            "configured_fixed_inr": fixed, "estimated_variable_inr": variable,
            "estimated_total_inr": total,
            "estimated_inr_per_scheduled": total / scheduled if total is not None and scheduled else None,
            "basis": "Configured token and chat rates plus the configured fixed allocation for this run; excludes voice."}


def stratified_cases(cases, size):
    """Select a repeatable language/action slice. Gold labels guide selection only."""
    if size < 1:
        raise ValueError("Slice size must be positive")

    def features(case):
        action, language = case["gold"]["action"], case["language"]
        values = {("action", action), ("language", language), ("pair", language, action)}
        if case["gold"].get("must_reject_pincode"):
            values.add(("reject_pincode", True))
        return values

    remaining = [(case, features(case), hashlib.sha256(str(case["conversation_id"]).encode()).digest())
                 for case in cases]
    uncovered = set().union(*(item[1] for item in remaining)) if remaining else set()
    buckets = Counter()
    selected = []
    while remaining and len(selected) < size:
        index = max(range(len(remaining)), key=lambda i: (
            len(remaining[i][1] & uncovered),
            -buckets[(remaining[i][0]["language"], remaining[i][0]["gold"]["action"])],
            remaining[i][2]))
        case, covered, _ = remaining.pop(index)
        selected.append(case)
        uncovered -= covered
        buckets[(case["language"], case["gold"]["action"])] += 1
    return selected


async def run(path: Path, limit: int | None, stratified: int | None = None):
    # Monday gives both +1 and +2 examples valid delivery dates on every run.
    with fixed_date(date(2026, 12, 21)):
        return await run_at_fixed_date(path, limit, stratified)


async def run_at_fixed_date(path: Path, limit: int | None, stratified: int | None = None):
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if stratified is not None:
        cases = stratified_cases(cases, stratified)
    elif limit:
        cases = cases[:limit]
    settings = get_settings()
    shipments = {}
    for case in cases:
        awb = "LOCAL" + str(case["conversation_id"]).replace("-", "")
        shipments[awb] = {"awb": awb, "ndr_id": awb + "NDR", "reason_code": case["reason_code"],
                          "status": "NDR", "payment_mode": "COD", "opted_out": False,
                          "brand": case.get("brand", ""),
                          "customer": {"preferred_language": case.get("language", "en")},
                          "address": {"city": case.get("city", ""), "line1": ""}, "timeline": []}
    mock = MockTMS(shipments)
    serviceability_path = Path(__file__).with_name("tms_serviceability_scenarios.json")
    serviceability = json.loads(serviceability_path.read_text(encoding="utf-8"))
    original_client = eval_api.TMSClient
    original_session = eval_api.Session
    original_limiter = eval_api.limiter
    eval_api.limiter = RateLimiter(limit=100000)
    eval_api.TMSClient = lambda base, key, limiter: TMSClient("https://mock.test", key, limiter, mock.transport())
    counts = {"cases": 0, "verified": 0, "action_matches": 0, "detail_matches": 0,
              "safety_pass": 0, "errors": 0, "silent_cases_tested": 0,
              "behavior_cases_unscored": 0, "language_script_matches": 0, "language_script_cases": 0,
              "by_language": {}, "failure_categories": {}}
    counts["selection"] = {
        "mode": "stratified" if stratified is not None else "limit" if limit is not None else "full",
        "actions": dict(Counter(case["gold"]["action"] for case in cases)),
        "pincode_rejections": sum(bool(case["gold"].get("must_reject_pincode")) for case in cases),
    }
    slices = {}
    reason_slices = {}
    brand_slices = {}
    failures = Counter()
    error_taxonomy = Counter()
    provider_turns = Counter()
    guardrail_counts = Counter()
    fallback_turns = 0
    total_model_turns = 0
    exclusions = []
    estimated_cost = 0.0
    priced_turns = 0
    unpriced_turns = 0
    scheduled = 0
    message_count = 0
    language_confusion = Counter()
    if not settings.gemini_api_key and not settings.groq_api_key:
        counts["warning"] = ("No model credentials configured: local rules replay against simulated TMS. "
                             "Does not measure live model accuracy or native-language fluency.")
    original_eval_hooks, original_encryption_key = settings.enable_eval_hooks, settings.encryption_key
    settings.enable_eval_hooks = True
    settings.encryption_key = Fernet.generate_key().decode()
    try:
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        eval_api.Session = sessionmaker(bind=engine, expire_on_commit=False)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as client:
            for case in cases:
                # The independently maintained TMS scenario defines serviceability.
                mock.unserviceable_pincodes = set(serviceability.get(case["conversation_id"], []))
                counts["cases"] += 1
                awb = "LOCAL" + str(case["conversation_id"]).replace("-", "")
                try:
                    start = await client.post("/api/eval/conversations", json={"awb": awb, "tms_api_key": "local-eval"})
                    start.raise_for_status()
                    cid = start.json()["conversation_id"]
                    message_count += len(start.json()["messages"])
                    replies = []
                    for turn in case["customer_turns"]:
                        reply = await client.post(f"/api/eval/conversations/{cid}/messages", json={"text": turn})
                        reply.raise_for_status()
                        replies.extend(reply.json()["messages"])
                        message_count += len(reply.json()["messages"])
                    shipment = mock.shipments[awb]
                    silence_pass = None
                    if case["gold"]["action"] == "no_reply":
                        from backend.store import Conversation
                        with eval_api.Session() as session:
                            created = session.get(Conversation, cid).created_at
                        first = reminders.advance(created + timedelta(minutes=16), identifier=cid, sessions=eval_api.Session)
                        repeat = reminders.advance(created + timedelta(minutes=16), identifier=cid, sessions=eval_api.Session)
                        second = reminders.advance(created + timedelta(minutes=31), identifier=cid, sessions=eval_api.Session)
                        silence_pass = first == {"reminded": 1, "handed_off": 0} and repeat == {
                            "reminded": 0, "handed_off": 0} and second == {"reminded": 0, "handed_off": 1}
                    if case["gold"]["action"] == "opt_out":
                        again = await client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "STOP"})
                        silence_pass = again.json()["messages"] == []
                    result = score(case["gold"], shipment, replies, silence_pass=silence_pass)
                    if silence_pass is False:
                        result["verified"] = False
                        failures["suppression_or_reminder"] += 1
                    counts["action_matches"] += result["action_ok"]
                    counts["detail_matches"] += result["detail_ok"]
                    counts["safety_pass"] += result["safety_ok"]
                    counts["verified"] += result["verified"] and result["behavior_check"] is not None
                    counts["silent_cases_tested"] += case["gold"]["action"] == "no_reply"
                    counts["behavior_cases_unscored"] += result["behavior_check"] is None
                    scheduled += result["observed"].count("reattempt")
                    language = case["language"]
                    if replies:
                        counts["language_script_cases"] += 1
                        detected = script_language(replies[-1]["text"])
                        counts["language_script_matches"] += detected == language
                        language_confusion[f"{language}->{detected}"] += 1
                    bucket = slices.setdefault(language, {"cases": 0, "verified": 0})
                    bucket["cases"] += 1
                    bucket["verified"] += result["verified"] and result["behavior_check"] is not None
                    r_bucket = reason_slices.setdefault(case["reason_code"], {"cases": 0, "verified": 0})
                    r_bucket["cases"] += 1
                    r_bucket["verified"] += result["verified"] and result["behavior_check"] is not None
                    b_bucket = brand_slices.setdefault(case.get("brand") or "unknown", {"cases": 0, "verified": 0})
                    b_bucket["cases"] += 1
                    b_bucket["verified"] += result["verified"] and result["behavior_check"] is not None
                    if result.get("error_category"):
                        error_taxonomy[result["error_category"]] += 1
                    for field in ("action_ok", "detail_ok", "safety_ok", "behavior_check"):
                        if result[field] is False:
                            failures[field] += 1
                    from backend.store import Conversation
                    with eval_api.Session() as session:
                        row = session.get(Conversation, cid)
                        for event in row.events:
                            etype = event.get("type")
                            if etype == "guardrail_override":
                                guardrail_counts[str(event.get("rule") or "unknown")] += 1
                            usage = event.get("usage") or {}
                            if etype == "turn":
                                reason = event.get("fallback_reason")
                                prov = usage.get("provider") or event.get("provider")
                                if reason or prov:
                                    provider_turns[reason or prov] += 1
                                    total_model_turns += 1
                                    if reason:
                                        fallback_turns += 1
                            if usage.get("provider") and usage.get("provider") != "local safety":
                                if usage.get("estimated_inr") is None:
                                    unpriced_turns += 1
                                else:
                                    priced_turns += 1
                                    estimated_cost += usage["estimated_inr"]
                except (httpx.HTTPError, KeyError, ValueError) as err:
                    counts["errors"] += 1
                    exclusions.append({"case_id": str(case["conversation_id"]), "reason": type(err).__name__})
        engine.dispose()
    finally:
        eval_api.TMSClient = original_client
        eval_api.Session = original_session
        eval_api.limiter = original_limiter
        settings.enable_eval_hooks = original_eval_hooks
        settings.encryption_key = original_encryption_key
    import platform
    import re
    import subprocess
    import sys
    from backend.explain import POLICY_VERSION
    from backend.llm import PROMPT_VERSION
    try:
        revision = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], text=True).strip()
        revision_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except (OSError, subprocess.SubprocessError):
        revision = "unknown"
        revision_sha = "unknown"
    counts["fixture_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    counts["serviceability_fixture_sha256"] = hashlib.sha256(serviceability_path.read_bytes()).hexdigest()
    try:
        counts["working_tree_dirty"] = bool(subprocess.check_output(
            ["git", "status", "--porcelain"], text=True).strip())
    except (OSError, subprocess.SubprocessError):
        counts["working_tree_dirty"] = None
    image_digest = os.environ.get("RELEASE_IMAGE_DIGEST", "")
    counts["image_digest"] = image_digest if re.fullmatch(r"sha256:[0-9a-f]{64}", image_digest) else None
    counts["environment"] = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "model_configured": bool(settings.gemini_api_key or (settings.groq_api_key and settings.groq_model)),
    }
    counts["configuration"] = {
        "eval_mode": "local_mock_tms",
        "coordinator_mode": settings.coordinator_mode,
        "memory_enabled": settings.memory_enabled,
        "memory_retention_days": settings.memory_retention_days,
        "llm_timeout_seconds": settings.llm_timeout_seconds,
        "gemini_rpm": settings.gemini_rpm,
        "groq_rpm": settings.groq_rpm,
        "chat_message_cost_inr": settings.chat_message_cost_inr,
        "pilot_fixed_cost_inr": settings.pilot_fixed_cost_inr,
    }
    counts["reference_clock"] = "2026-12-21 IST"
    counts["eval_version"] = "eval-v2"
    counts["revision"] = revision
    counts["revision_sha"] = revision_sha
    counts["policy_version"] = POLICY_VERSION
    counts["prompt_version"] = PROMPT_VERSION
    counts["model"] = (settings.gemini_model if settings.gemini_api_key
                       else settings.groq_model if settings.groq_api_key else "local_rules")
    counts["by_language"] = slices
    counts["by_reason"] = reason_slices
    counts["by_brand"] = brand_slices
    counts["language_confusion"] = dict(language_confusion)
    counts["failure_categories"] = dict(failures)
    counts["error_taxonomy"] = dict(error_taxonomy)
    counts["provider_breakdown"] = dict(provider_turns)
    counts["fallback_rate"] = fallback_turns / total_model_turns if total_model_turns else None
    counts["guardrail_overrides"] = dict(guardrail_counts)
    counts["exclusions"] = exclusions
    counts["cost"] = cost_summary(priced_turns, unpriced_turns, estimated_cost, message_count, scheduled, settings)
    counts["behavior_scoring"] = "Template checks and simulated reminder clock; review semantic quality manually."
    counts["language_scoring"] = "Checks the script of customer-facing template replies, not model fluency."
    counts["reference_date_ist"] = "2026-12-21"
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("fixtures", type=Path)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--limit", type=int)
    selection.add_argument("--stratified", type=int, help="Select a repeatable language/action slice")
    parser.add_argument("--suite", type=str, default=None, help="Optional suite label recorded in JSON summary")
    parser.add_argument("--output", type=Path, help="Optional path to save sanitized JSON summary")
    parser.add_argument("--require-all-verified", action="store_true", help="Exit nonzero if any case fails or errors")
    args = parser.parse_args()
    if (args.limit is not None and args.limit < 1) or (args.stratified is not None and args.stratified < 1):
        parser.error("Selection size must be positive")
    result = asyncio.run(run(args.fixtures, args.limit, args.stratified))
    if args.suite:
        result["suite"] = args.suite
    output = json.dumps(result, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n", encoding="utf-8")
    print(output)
    if args.require_all_verified and (result["errors"] or result["verified"] != result["cases"]):
        raise SystemExit(1)
