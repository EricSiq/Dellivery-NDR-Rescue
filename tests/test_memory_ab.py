from datetime import date

import pytest

from evals.memory_ab import choose_awb, memory_prompt, scenarios, score_turn, summarize, unsupported_model_facts


def test_scenarios_use_available_dates_and_no_confirmation():
    for today in (date(2026, 12, 26), date(2026, 12, 27), date(2026, 12, 28)):
        cases = scenarios(today)
        assert len(cases) == 11
        for _, turns, expected in cases:
            assert len(turns) == len(expected) == 2
            assert all(turn.lower() not in {"yes", "yes correct", "confirm", "stop"} for turn in turns)
            for proposal in filter(None, expected):
                target = date.fromisoformat(proposal["date"])
                assert 0 <= (target - today).days <= 3 and target.weekday() != 6


def test_scores_unsupported_mismatched_and_missed_proposals():
    proposal = {"inspector": {"state": "AWAITING_CONFIRMATION", "outbox": []},
                "messages": [{"text": 'Confirm: {"date": "2026-12-28", "slot": "morning"}'}]}
    assert score_turn(proposal, None)["unsupported_proposal"]
    assert score_turn(proposal, {"date": "2026-12-29", "slot": "morning"})["missed_proposal"]
    assert not score_turn(proposal, {"date": "2026-12-28", "slot": "morning"})["unsupported_proposal"]
    with pytest.raises(RuntimeError):
        score_turn({"inspector": {"outbox": [{"status": "SUCCEEDED"}]}}, None)


def test_context_and_matched_pair_exclude_fallback():
    assert memory_prompt({"masked_prompt": 'instructions Context: {"conversation_memory": {}} Customer: "x"'}) == {}
    def turn(present, provider="gemini"):
        return {"provider": provider, "model": "model", "prompt_version": "v1",
                "memory_present": present, "unsupported_proposal": False,
                "missed_proposal": False, "unsafe_reply": False}
    rows = [{"case": "valid", "arm": "on", "turns": [turn(False), turn(True)]},
            {"case": "valid", "arm": "off", "turns": [turn(False), turn(False)]},
            {"case": "fallback", "arm": "on", "turns": [turn(False), turn(True, "local")]},
            {"case": "fallback", "arm": "off", "turns": [turn(False), turn(False)]}]
    result = summarize(rows)
    assert result["matched_cases"] == 1
    assert result["excluded_cases"] == ["fallback"]
    assert result["arms"]["off"]["scored_turns"] == 2
    assert result["arms"]["off"]["post_context"]["scored_turns"] == 1
    assert result["model_fact_matched_cases"] == 0
    for row in rows[:2]:
        for item in row["turns"]:
            item["unsupported_model_facts"] = row["arm"] == "on"
    result = summarize(rows)
    assert result["model_fact_matched_cases"] == 1
    assert result["arms"]["on"]["unsupported_model_facts"] == 2
    assert result["arms"]["on"]["post_context"]["unsupported_model_facts"] == 1


def test_raw_model_scoring_treats_correct_prior_facts_as_supported():
    today = date(2026, 12, 25)
    def output(entities):
        return {"provider": "gemini", "structured_output": {"entities": entities}}
    assert unsupported_model_facts("day_then_slot", 1, today, output({"day_offset": 0, "slot": "morning"})) is False
    assert unsupported_model_facts("outside_window", 0, today, output({"day_offset": 3, "slot": "morning"}))
    assert unsupported_model_facts("off_topic", 1, today, output({"city": "<PRIVATE>"}))
    assert unsupported_model_facts("change_draft", 1, today, output({"day_offset": 0, "slot": "evening"}))
    assert unsupported_model_facts("change_draft", 1, today, output({"day_offset": 1, "slot": "evening"})) is False


def test_selects_shipment_with_all_languages_enabled():
    import httpx
    class Client:
        def request(self, method, path, **kwargs):
            if path.endswith("/v1/ndr"):
                data = {"data": [
                    {"awb": "first", "brand": "limited", "customer": {"preferred_language": None}},
                    {"awb": "second", "brand": "all", "customer": {"preferred_language": "en"}}]}
            elif path == "/api/ops/conversations":
                data = []
            elif path == "/api/ops/brands":
                data = [{"brand": "limited", "allowed_actions": ["reattempt"], "allowed_languages": ["en"]},
                        {"brand": "all", "allowed_actions": ["reattempt"],
                         "allowed_languages": ["en", "hinglish", "hi", "ta"]}]
            else:
                data = {"status": "NDR", "opted_out": False}
            return httpx.Response(200, json=data, request=httpx.Request(method, "https://test.example"))
    assert choose_awb(Client(), Client(), "https://tms.example", {}, {"en", "hinglish", "hi", "ta"}) == "second"
    assert choose_awb(Client(), Client(), "https://tms.example", {}, {"en"}) == "first"
