from backend.agent import private_prompt, restore_entities, reply_for
import pytest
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


def test_hinglish_topic_and_language_hints():
    from backend.agent import script_language

    assert script_language("Aaj kaun sa match hai?") == "hinglish"
    assert classify("Aaj kaun sa match hai?").intent == "off_topic"
    assert script_language("Ek sawaal batao") == "hinglish"


def test_native_digit_pincodes_normalize_to_tms_format():
    from backend.agent import normalize_pincode
    import pytest

    assert normalize_pincode("४११०२१") == "411021"
    assert normalize_pincode("௪௧௧௦௨௧") == "411021"
    with pytest.raises(ValueError):
        normalize_pincode("41102")


def test_unknown_private_tokens_are_rejected():
    with pytest.raises(ValueError, match="Unknown private token"):
        restore_entities({"line1": "PRIVATE99TOKEN"}, {"PRIVATE0TOKEN": "Sample"})


def test_opt_out_variants_and_promise_guard():
    from backend.agent import is_stop, safe_reply

    for message in ("STOP please", "Please stop!", "Do not contact me", "Don't message me", "நிறுத்து"):
        assert is_stop(message)
    assert not is_stop("address: 12 Road, landmark: bus stop")
    for message in ("We offer free shipping", "We will return your money", "இலவச டெலிவரி", "पैसे वापस",
                    "Aapko chhoot milegi", "paise wapas", "No shipping fee"):
        assert not safe_reply(message)
    assert safe_reply("Please contact the delivery desk.")
    assert classify("Can I get free delivery?").intent == "discount_demand"


def test_confirmation_requires_an_unambiguous_response():
    from backend.agent import is_confirmation

    for text in ("Yes, please", "Yes, go ahead", "haan kar do", "ஆம் உறுதிப்படுத்துகிறேன்"):
        assert is_confirmation(text)
    for text in ("Yes, but evening", "No, don't confirm", "yes tomorrow", "maybe"):
        assert not is_confirmation(text)
