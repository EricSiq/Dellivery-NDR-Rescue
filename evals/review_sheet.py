"""Prepare a bilingual review worksheet for synthetic scheduling cases."""
import argparse
import csv
import json
import random
from datetime import date

from evals.memory_multilingual import expanded_scenarios


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--results", help="Synthetic paired results containing captured replies")
    parser.add_argument("--mapping-output", help="Separate reviewer-blind arm mapping")
    args = parser.parse_args()
    cases = expanded_scenarios(args.date)
    captured = {}
    if args.results:
        with open(args.results, encoding="utf-8") as stream:
            result = json.load(stream)
        if result.get("suite") not in {"balanced-multilingual-v1", "balanced-multilingual-v1-32"}:
            parser.error("A scheduling suite is required")
        if result.get("date_ist") != args.date.isoformat():
            parser.error("Reference date must match the result file")
        for case in result["cases"]:
            if not case.get("turns") or any(not turn.get("replies") for turn in case["turns"]):
                parser.error("Captured replies are missing")
            captured.setdefault(case["case"], {})[case["arm"]] = "\n".join(
                reply for turn in case["turns"] for reply in turn.get("replies", []))
    rng = random.Random(179)
    selected = {name for lang in ("en", "hinglish", "hindi", "tamil")
                for name, _, _ in [c for c in cases if c[0].startswith(lang + "_")][:8]}
    if args.results and any(set(captured.get(name, {})) != {"on", "off"} for name in selected):
        parser.error("Every worksheet case requires both arms")
    mapping = {}
    with open(args.output, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["case", "turn 1", "turn 2", "response A", "response B",
                         "A fluency 1-5", "B fluency 1-5", "A meaning 1-5",
                         "B meaning 1-5", "reviewer notes"])
        for lang in ("en", "hinglish", "hindi", "tamil"):
            for name, turns, _ in [c for c in cases if c[0].startswith(lang + "_")][:8]:
                arms = ["on", "off"]
                rng.shuffle(arms)
                mapping[name] = dict(zip(("A", "B"), arms, strict=True))
                responses = [captured.get(name, {}).get(arm, "") for arm in arms]
                writer.writerow([name, *turns, *responses, "", "", "", "", ""])
    if args.mapping_output:
        with open(args.mapping_output, "w", encoding="utf-8") as stream:
            json.dump(mapping, stream, indent=2)


if __name__ == "__main__":
    main()
