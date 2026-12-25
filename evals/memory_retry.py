"""Run one sensitivity pass for excluded pairs from a completed study."""
import argparse
import json
from pathlib import Path

from evals import memory_actions, memory_multilingual
from evals.host_probe import validate_url
from evals.memory_ab import run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--suite", choices=["scheduling", "actions"], required=True)
    parser.add_argument("--execute-live", action="store_true", required=True)
    parser.add_argument("--seed", type=int, default=154)
    parser.add_argument("--delay-seconds", type=float, default=18)
    args = parser.parse_args()
    original = json.loads(args.input.read_text(encoding="utf-8"))
    if not original.get("complete") or args.delay_seconds < 0:
        parser.error("A completed input and nonnegative delay are required")
    excluded = original["results"]["excluded_cases"]
    if not excluded:
        parser.error("No excluded cases to retry")
    suite = memory_multilingual if args.suite == "scheduling" else memory_actions
    scenarios = suite.expanded_scenarios if args.suite == "scheduling" else suite.scenarios
    result = run(validate_url(args.origin), args.delay_seconds, args.seed, args.output,
                 excluded, 65, scenarios, suite.fact_score)
    if result["revision"] != original["revision"] or result["date_ist"] != original["date_ist"]:
        raise ValueError("Retry revision or IST date changed. Do not combine these runs.")
    result["suite"] = original.get("suite")
    result["retry_of"] = args.input.name
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
