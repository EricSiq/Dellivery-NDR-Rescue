"""Summarize paired multilingual results without exposing conversation text."""
import argparse
import json
from collections import Counter
from math import comb
from pathlib import Path

from evals.memory_ab import summarize

METRICS = ("unsupported_model_facts", "unsupported_proposal", "missed_proposal", "unsafe_reply")


def exact_p(discordant_on, discordant_off):
    """Two-sided exact binomial test of equal paired error probabilities."""
    n = discordant_on + discordant_off
    if not n:
        return 1.0
    return min(1.0, 2 * sum(comb(n, k) for k in range(min(discordant_on, discordant_off) + 1)) / 2**n)


def report(rows):
    summary = summarize(rows)
    by_case = {}
    for row in rows:
        if row["arm"] in by_case.setdefault(row["case"], {}):
            raise ValueError("Duplicate case/arm")
        by_case[row["case"]][row["arm"]] = row["turns"]
    matched = summary["matched_case_names"]
    def subset(names):
        result = {}
        for metric in METRICS:
            pairs = []
            for name in names:
                on, off = (by_case[name][arm][1].get(metric) for arm in ("on", "off"))
                if isinstance(on, bool) and isinstance(off, bool):
                    pairs.append((on, off))
            n = len(pairs)
            on_only = sum(on and not off for on, off in pairs)
            off_only = sum(off and not on for on, off in pairs)
            result[metric] = {
                "pairs": n, "off_errors": sum(off for _, off in pairs),
                "on_errors": sum(on for on, _ in pairs),
                "on_only": on_only, "off_only": off_only,
                "risk_difference_on_minus_off": (on_only - off_only) / n if n else None,
                "exact_mcnemar_p": exact_p(on_only, off_only) if n else None,
            }
        return result
    languages = sorted({name.split("_", 1)[0] for name in by_case})
    return {"attempted_cases": len(by_case), "matched_cases": len(matched),
            "excluded_cases": summary["excluded_cases"],
            "post_context": subset(matched),
            "by_language": {
                lang: {"attempted": sum(n.startswith(lang + "_") for n in by_case),
                       "matched": sum(n.startswith(lang + "_") for n in matched),
                       "post_context": subset([n for n in matched if n.startswith(lang + "_")])}
                for lang in languages},
            "provider_turns": dict(Counter(str(t.get("provider")) for row in rows for t in row["turns"]))}


def with_retry(original, retry):
    if not original.get("complete") or not retry.get("complete"):
        raise ValueError("Both runs must be complete")
    if any(original.get(k) != retry.get(k) for k in ("revision", "date_ist")):
        raise ValueError("Revision and IST date must match")
    excluded = set(original["results"]["excluded_cases"])
    retried = {row["case"] for row in retry["cases"]}
    if retried != excluded:
        raise ValueError("Retry must cover exactly the originally excluded cases")
    # Keep every originally valid pair. Never select between repeated valid outputs.
    rows = [row for row in original["cases"] if row["case"] not in excluded]
    rows.extend(retry["cases"])
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--retry", type=Path, help="One sensitivity pass for excluded pairs")
    args = parser.parse_args()
    data = json.loads(args.input.read_text(encoding="utf-8"))
    if not data.get("complete"):
        parser.error("Input is an incomplete run")
    rows = data["cases"]
    if args.retry:
        retry = json.loads(args.retry.read_text(encoding="utf-8"))
        rows = with_retry(data, retry)
    print(json.dumps(report(rows), indent=2))


if __name__ == "__main__":
    main()
