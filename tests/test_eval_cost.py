from types import SimpleNamespace

from evals.run_eval import cost_summary


def test_eval_cost_uses_explicit_rates_and_denominator():
    settings = SimpleNamespace(gemini_api_key="test", groq_api_key="", groq_model="",
                               chat_message_cost_inr=0.5, pilot_fixed_cost_inr=2.0)
    result = cost_summary(3, 0, 1.0, 10, 2, settings)
    assert result["estimated_chat_inr"] == 5
    assert result["estimated_total_inr"] == 8
    assert result["estimated_inr_per_scheduled"] == 4
    assert cost_summary(3, 1, 1.0, 10, 2, settings)["estimated_total_inr"] is None
    assert cost_summary(3, 0, 1.0, 10, 0, settings)["estimated_inr_per_scheduled"] is None
