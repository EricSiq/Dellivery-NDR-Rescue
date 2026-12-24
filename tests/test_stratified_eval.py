from evals.run_eval import stratified_cases


def test_stratified_selection_is_repeatable_and_covers_safety():
    cases = [{"conversation_id": str(i), "language": language,
              "gold": {"action": action, "must_reject_pincode": action == "address_update"}}
             for i, (language, action) in enumerate(
                 (language, action) for language in ("en", "hi", "ta", "hinglish")
                 for action in ("reattempt", "opt_out", "address_update", "no_promise"))]
    selected = stratified_cases(cases, 16)
    assert selected == stratified_cases(list(reversed(cases)), 16)
    assert len({c["language"] for c in selected}) == 4
    assert {c["gold"]["action"] for c in selected} == {"reattempt", "opt_out", "address_update", "no_promise"}
