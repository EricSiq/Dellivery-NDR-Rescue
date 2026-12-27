"""Prepare a bilingual review worksheet for synthetic scheduling cases."""
import argparse
import csv
from datetime import date

from evals.memory_multilingual import expanded_scenarios


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    cases = expanded_scenarios(args.date)
    with open(args.output, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["case", "turn 1", "turn 2", "response A", "response B",
                         "A fluency 1-5", "B fluency 1-5", "A meaning 1-5",
                         "B meaning 1-5", "reviewer notes"])
        for lang in ("en", "hinglish", "hindi", "tamil"):
            for name, turns, _ in [c for c in cases if c[0].startswith(lang + "_")][:8]:
                writer.writerow([name, *turns, "", "", "", "", "", "", ""])


if __name__ == "__main__":
    main()
