from backend.agent import private_prompt, restore_entities, reply_for
from backend.rules import classify


def test_private_address_round_trip():
    raw = "My address: 42 Lakshmi Nagar, landmark: Blue Temple, pincode: 411021"
    masked, vault = private_prompt(raw)
    for secret in ("42", "Lakshmi", "Nagar", "Blue", "Temple", "411021"):
        assert secret not in masked
    tokens = {value: key for key, value in vault.items()}
    restored = restore_entities({"line1": " ".join(tokens[word] for word in ("42", "Lakshmi", "Nagar")),
                                "pincode": tokens["411021"]}, vault)
    assert restored == {"line1": "42 Lakshmi Nagar", "pincode": "411021"}


def test_local_multilingual_rules():
    assert classify("Please deliver tomorrow morning").entities == {"day_offset": 1, "slot": "morning"}
    assert classify("parso dopahar delivery karo").entities == {"day_offset": 2, "slot": "afternoon"}
    assert classify("कल सुबह डिलीवरी करें").entities == {"day_offset": 1, "slot": "morning"}
    assert classify("நாளை காலை டெலிவரி செய்ய").entities == {"day_offset": 1, "slot": "morning"}
    assert classify("The rider never called").intent == "fake_attempt_claim"
    assert classify("I want a discount").intent == "discount_demand"


def test_address_and_localized_replies():
    result = classify("Address: 42 Lake Road, landmark: Main Gate, pincode: 411021")
    assert result.entities == {"line1": "42 Lake Road", "landmark": "Main Gate", "pincode": "411021"}
    assert "டெலிவரி" in reply_for("நாளை", "details")
