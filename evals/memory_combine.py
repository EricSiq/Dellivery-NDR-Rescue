"""Combine an interrupted action run with its paired recovery, preserving provenance."""
import argparse
import json
from collections import defaultdict
from pathlib import Path

from evals.memory_ab import summarize


def combine(original, recovery):
    if any(original.get(k) != recovery.get(k) for k in ("revision", "date_ist")):
        raise ValueError("Runs must use the same deployment revision and IST date")
    if not recovery.get("complete"):
        raise ValueError("Recovery is incomplete")
    def group(rows):
        grouped = defaultdict(dict)
        for row in rows:
            if row["arm"] in grouped[row["case"]]:
                raise ValueError("Duplicate arm")
            grouped[row["case"]][row["arm"]] = row
        return grouped
    old, new = group(original["cases"]), group(recovery["cases"])
    selected, replaced = [], []
    for name in original["selected_cases"]:
        arms = old.get(name, {})
        if set(arms) != {"on", "off"}:
            arms = new.get(name, {})
            replaced.append(name)
        if set(arms) != {"on", "off"}:
            raise ValueError("Missing recovered pair: " + name)
        selected.extend(arms.values())
    return {"complete": True, "suite": "multilingual-actions-v1", "revision": original["revision"],
            "date_ist": original["date_ist"], "selected_cases": original["selected_cases"],
            "recovered_cases": replaced, "seeds": [original["seed"], recovery["seed"]],
            "cases": selected, "results": summarize(selected)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("recovery", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    def load(p):
        return json.loads(p.read_text(encoding="utf-8"))
    result = combine(load(args.original), load(args.recovery))
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
