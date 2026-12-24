from backend.policy import opening_tone


def test_brand_tone_applies_to_each_supported_language():
    for language in ("en", "hinglish", "hi", "ta"):
        assert opening_tone("message", "neutral", language) == "message"
        assert opening_tone("message", "friendly", language) != "message"
        assert opening_tone("message", "formal", language) != opening_tone("message", "friendly", language)
