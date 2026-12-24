from backend.store import BrandConfig

ALL_ACTIONS = ("reattempt", "address_update", "prepaid", "rto")
PILOT_BRANDS = ("Wakefit", "Plum", "boAt", "Sugar Cosmetics", "Mamaearth", "Bewakoof",
                "Lenskart Lite", "Bombay Shaving Co", "Snitch", "The Souled Store")


def get_policy(session, tenant, brand):
    row = session.get(BrandConfig, (tenant, brand))
    return {"brand": brand, "tone": row.tone if row else "neutral",
            "allowed_actions": row.allowed_actions if row else list(ALL_ACTIONS)}


def action_allowed(session, conversation, action):
    return action == "opt_out" or action in get_policy(
        session, conversation.tenant_id, conversation.brand)["allowed_actions"]


def opening_tone(text, tone, language):
    greetings = {
        "en": {"friendly": "Hello! ", "formal": "Hello. "},
        "hinglish": {"friendly": "Namaste! ", "formal": "Namaskar. "},
        "hi": {"friendly": "नमस्ते! ", "formal": "नमस्कार। "},
        "ta": {"friendly": "வணக்கம்! ", "formal": "மதிப்பிற்குரிய வாடிக்கையாளரே, "},
    }
    return greetings.get(language, {}).get(tone, "") + text
