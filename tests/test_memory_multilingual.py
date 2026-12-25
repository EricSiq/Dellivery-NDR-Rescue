from datetime import date, timedelta

from evals.memory_multilingual import FAMILIES, PHRASES, definitions, fact_score
from evals.memory_report import exact_p, report, with_retry
from evals.memory_combine import combine
from evals import memory_actions
import pytest


def test_balanced_suite_all_weekdays():
    for delta in range(7):
        today = date(2026, 12, 21) + timedelta(days=delta)
        cases, facts = definitions(today)
        assert len(cases) == len(PHRASES) * len(FAMILIES) == 40
        assert len(facts) == len(cases)
        for _, turns, expected in cases:
            assert len(turns) == len(expected) == 2
            for proposal in filter(None, expected):
                target = date.fromisoformat(proposal["date"])
                assert 0 <= (target - today).days <= 3 and target.weekday() != 6


def test_fact_score_excludes_redacted_addresses_and_detects_wrong_slots():
    today = date(2026, 12, 21)
    inspector = {"provider": "gemini", "structured_output": {
        "entities": {"day_offset": 0, "slot": "morning", "city": "<PRIVATE>"}}}
    assert fact_score("en_day_slot", 1, today, inspector) is False
    inspector["structured_output"]["entities"]["slot"] = "evening"
    assert fact_score("en_day_slot", 1, today, inspector) is True
    inspector["provider"] = "local rules"
    assert fact_score("en_day_slot", 1, today, inspector) is None


def test_exact_p_and_paired_reporting():
    assert exact_p(0, 0) == 1
    assert exact_p(0, 4) == 0.125
    def turn(memory, error):
        return {"provider": "gemini", "model": "m", "prompt_version": "v",
                "memory_present": memory, "unsupported_model_facts": error,
                "unsupported_proposal": False, "missed_proposal": False, "unsafe_reply": False}
    rows = [{"case": "en_test", "arm": "on", "turns": [turn(False, False), turn(True, False)]},
            {"case": "en_test", "arm": "off", "turns": [turn(False, False), turn(False, True)]}]
    metric = report(rows)["post_context"]["unsupported_model_facts"]
    assert metric["off_only"] == 1 and metric["on_only"] == 0
    assert metric["risk_difference_on_minus_off"] == -1


def test_action_suite_covers_all_languages_without_confirmations():
    cases = memory_actions.scenarios(date(2026, 12, 25))
    assert len(cases) == 24
    assert {name.split("_", 1)[0] for name, _, _ in cases} == set(PHRASES)
    assert all(len(turns) == len(expected) == 2 for _, turns, expected in cases)
    assert all(t.casefold() not in {"yes", "confirm", "stop"} for _, turns, _ in cases for t in turns)
    with pytest.raises(ValueError):
        memory_actions.scenarios(date(2026, 12, 26))


def test_recovery_requires_matching_revision_and_complete_pairs():
    def row(case, arm):
        return {"case": case, "arm": arm, "turns": []}
    original = {"revision": "r", "date_ist": "d", "seed": 1, "selected_cases": ["en_a", "en_b"],
                "cases": [row("en_a", "on"), row("en_a", "off"), row("en_b", "on")]}
    recovery = {"revision": "r", "date_ist": "d", "seed": 2, "complete": True,
                "cases": [row("en_b", "on"), row("en_b", "off")]}
    result = combine(original, recovery)
    assert result["recovered_cases"] == ["en_b"]
    assert len(result["cases"]) == 4
    with pytest.raises(ValueError):
        combine(original, {**recovery, "revision": "other"})
    primary = {"complete": True, "revision": "r", "date_ist": "d",
               "results": {"excluded_cases": ["en_b"]}, "cases": original["cases"]}
    assert len(with_retry(primary, recovery)) == 4
    with pytest.raises(ValueError):
        with_retry(primary, {**recovery, "cases": []})
