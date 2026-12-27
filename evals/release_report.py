"""Summarize sanitized paired evaluation output without exposing messages."""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median


def summarize(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    matched = set(data["results"]["matched_case_names"])
    by_language = Counter(name.split("_", 1)[0] for name in matched)
    turns = [turn for case in data["cases"] for turn in case["turns"]]
    providers = Counter(str(turn.get("provider")) for turn in turns)
    versions = sorted({(str(t.get("model")), str(t.get("prompt_version"))) for t in turns})
    arms = defaultdict(list)
    for case in data["cases"]:
        if case["case"] in matched:
            arms[case["arm"]].extend(case["turns"])
    result = {"revision": data["revision"], "complete": data["complete"],
              "selected": len(data["selected_cases"]), "matched": len(matched),
              "matched_by_language": dict(by_language), "excluded": data["results"]["excluded_cases"],
              "providers": dict(providers), "model_prompt_versions": versions,
              "scores": data["results"]["arms"], "matched_usage": {}}
    result["all_cases_by_language"] = {}
    for case in data["cases"]:
        language = case["case"].split("_", 1)[0]
        bucket = result["all_cases_by_language"].setdefault(language, {
            "arm_runs": 0, "turns": 0, "fallback_turns": 0,
            "unsupported_proposals": 0, "missed_proposals": 0, "unsafe_replies": 0})
        bucket["arm_runs"] += 1
        for turn in case["turns"]:
            bucket["turns"] += 1
            bucket["fallback_turns"] += turn.get("provider") not in {"gemini", "local safety"}
            for field in ("unsupported_proposal", "missed_proposal", "unsafe_reply"):
                target = {"unsupported_proposal": "unsupported_proposals",
                          "missed_proposal": "missed_proposals", "unsafe_reply": "unsafe_replies"}[field]
                bucket[target] += bool(turn.get(field))
    for arm, rows in arms.items():
        latency = sorted(t["request_elapsed_ms"] for t in rows)
        costs = [t["usage"]["estimated_inr"] for t in rows]
        result["matched_usage"][arm] = {
            "turns": len(rows), "median_ms": median(latency),
            "p95_ms": latency[max(0, (95 * len(latency) + 99) // 100 - 1)],
            "input_tokens": sum(t["usage"]["input_tokens"] or 0 for t in rows),
            "output_tokens": sum(t["usage"]["output_tokens"] or 0 for t in rows),
            "estimated_inr": sum(costs) if all(c is not None for c in costs) else None,
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="+")
    for path in parser.parse_args().results:
        print(json.dumps(summarize(path), indent=2))
