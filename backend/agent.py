import re
from datetime import date, timedelta
from zoneinfo import ZoneInfo
from datetime import datetime

from pydantic import BaseModel, Field


class Extraction(BaseModel):
    detected_language: str
    intent: str
    entities: dict = Field(default_factory=dict)
    reply_text: str = ""


def is_stop(text: str) -> bool:
    return bool(re.search(r"\b(stop|unsubscribe)\b|बंद करो|நிறுத்து", text, re.I))



def script_language(text: str) -> str:
    if re.search(r"[\u0b80-\u0bff]", text):
        return "ta"
    if re.search(r"[\u0900-\u097f]", text):
        return "hi"
    if re.search(r"\b(kal|parso|haan|nahi|bhaiya|dopahar|sahi)\b", text, re.I):
        return "hinglish"
    return "en"


def validate_slot(day_offset: int, slot: str, today: date | None = None) -> dict:
    today = today or datetime.now(ZoneInfo("Asia/Kolkata")).date()
    if not 0 <= day_offset <= 3 or slot not in {"morning", "afternoon", "evening"}:
        raise ValueError("Invalid delivery window")
    target = today + timedelta(days=day_offset)
    if target.weekday() == 6:
        raise ValueError("Sunday is unavailable")
    return {"date": target.isoformat(), "slot": slot, "note": "Customer confirmed reattempt"}


def resolve_address(entities: dict, shipment: dict, pin_result: dict) -> dict:
    pin = str(entities.get("pincode") or "")
    if not re.fullmatch(r"[1-9][0-9]{5}", pin) or not (
        pin_result.get("pincode") == pin and pin_result.get("valid") is True
        and pin_result.get("serviceable") is True
    ):
        raise ValueError("Pincode unavailable")
    city = entities.get("city") or (shipment.get("address") or {}).get("city")
    if not all((entities.get("line1"), entities.get("landmark"), city)):
        raise ValueError("Address details required")
    return {"line1": entities["line1"], "landmark": entities["landmark"], "city": city, "pincode": pin}


def mask_text(text: str, known_values: list[str]) -> str:
    for index, value in enumerate(sorted(set(filter(None, known_values)), key=len, reverse=True)):
        text = re.sub(re.escape(value), f"<PRIVATE_{index}>", text, flags=re.I)
    text = re.sub(r"(?<!\d)(?:\+91[ -]?)?[6-9]\d{9}(?!\d)", "<PHONE>", text)
    return re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "<EMAIL>", text)


def safe_reply(text: str) -> bool:
    return not re.search(r"refund|discount|cashback|free\s+delivery|छूट|रिफंड|தள்ளுபடி|பணத்திருப்பம்",
                         text, re.I)


CONFIRM_TEMPLATES = {
    "en": "Please confirm this request",
    "hinglish": "Kya aap is request ko confirm karte hain",
    "hi": "कृपया इस अनुरोध की पुष्टि करें",
    "ta": "இந்தக் கோரிக்கையை உறுதிப்படுத்தவும்",
}
