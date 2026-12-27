import json
import subprocess
import sys

import pytest


@pytest.mark.parametrize("result", [
    {"suite": "multilingual-actions-v1", "date_ist": "2026-12-21", "cases": []},
    {"suite": "balanced-multilingual-v1", "date_ist": "2026-12-22", "cases": []},
    {"suite": "balanced-multilingual-v1", "date_ist": "2026-12-21",
     "cases": [{"case": "en_day_slot", "arm": "on", "turns": [{}]}]},
])
def test_review_rejects_incompatible_evidence(tmp_path, result):
    source = tmp_path / "results.json"
    output = tmp_path / "review.csv"
    source.write_text(json.dumps(result), encoding="utf-8")
    completed = subprocess.run([sys.executable, "-m", "evals.review_sheet", "--date", "2026-12-21",
        "--results", str(source), "--output", str(output)], capture_output=True)
    assert completed.returncode != 0
    assert not output.exists()
