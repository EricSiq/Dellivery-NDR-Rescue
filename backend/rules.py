"""Conservative local fallback for common delivery requests."""
import re
import unicodedata

from backend.agent import Extraction, script_language, strip_invisible
from backend.clock import today_ist


def ambiguous_schedule(text: str) -> bool:
    text = unicodedata.normalize("NFKC", strip_invisible(text)).casefold()
    timing = r"(?:today|tomorrow|morning|afternoon|evening|aaj|kal|parso|subah|dopahar|shaam|आज|कल|सुबह|दोपहर|शाम|நாளை|இன்று|காலை|மாலை|மதியம்)"
    return bool(re.search(
        rf"\b(?:not|never|don't|dont|do not)\s+(?:(?:deliver|delivery|on|in|the)\s+){{0,3}}{timing}"
        rf"|{timing}\s+(?:nahi|nahin|मत|नहीं|வேண்டாம்)"
        rf"|(?:नहीं|मत)\s+{timing}", text))


def parse_address(text: str) -> dict:
    pin = re.search(r"(?<!\d)\d{5,6}(?!\d)", text)
    if not pin:
        return {}
    prefix = text[:pin.start()].rstrip(" ,:.-")
    prefix = re.sub(r"(?:pincode|pin|postal code|पिनकोड|பின்கோடு)\s*[:=]?\s*$", "", prefix, flags=re.I).rstrip(" ,:")
    prefix = re.split(r"[.!।]\s*", prefix)[-1].strip()
    prefix = re.sub(r"^(?:change|update)\s+(?:my\s+)?address\s+to\s+", "", prefix, flags=re.I)
    prefix = re.sub(r"^(?:full address\s*:\s*|it is\s+|(?:(?:my|mera|meri|मेरा|मेरी|என்)\s+)?(?:address|पता|முகவரி)\s*[:=]?\s*)", "", prefix, flags=re.I)
    city = None
    city_match = re.search(r"[,;]\s*(?:city|शहर|நகரம்)\s*[:=]\s*([^,;]+)$", prefix, re.I)
    if city_match:
        city = city_match.group(1).strip()
        prefix = prefix[:city_match.start()].strip()
    marked = re.search(r"[,;]\s*(?:near|landmark|पास|அருகில்)\s*[:=]?\s+(.+)$", prefix, re.I)
    if marked:
        line1, landmark = prefix[:marked.start()].strip(), marked.group(1).strip()
    else:
        marked = re.search(r"[,;]\s*([^,;]+?)\s+(?:ke paas|के पास|அருகில்|அருகில் உள்ளது)$", prefix, re.I)
        if not marked:
            return {}
        line1, landmark = prefix[:marked.start()].strip(), marked.group(1).strip()
    result = {"line1": line1, "landmark": landmark, "pincode": pin.group()}
    if city:
        result["city"] = city
    return result


def classify(text: str, previous_intent: str | None = None) -> Extraction:
    text = strip_invisible(text)
    language = script_language(text)
    lower = unicodedata.normalize("NFKC", text).casefold()
    def has(pattern):
        return bool(re.search(pattern, lower, re.I))
    intent = "unknown"
    entities = {}
    if has(r"discount|refund|cashback|free\s+(?:delivery|shipping)|chh?oot|paise\s+wapas|"
           r"muft|thallupadi|ilavasam|छूट|रिफंड|पैसे\s+वापस|मुफ्त|தள்ளுபடி|இலவச|"
           r"பணத்திருப்பம்|பணம்\s+திருப்பி"):
        intent = "discount_demand"
    elif has(r"\b(fuck|shit|idiots?|stupid|useless|bastard|pagal|bekaar|hell)\b|बेवकूफ|बेकार|முட்டாள்|பயனற்றவர்|தொல்லை செய்யாதீர்கள்"):
        intent = "abuse"
    elif has(r"weather|cricket|politics|joke|recipe|mausam|khabar|\b(?:aaj|kal|kaun)\b.*\bmatch\b|\bmatch\b.*\b(?:kaun|score)\b|मौसम|मैच|क्रिकेट|வானிலை|கிரிக்கெட்|ஸ்கோர்"):
        intent = "off_topic"
    elif has(r"(rider|driver).*(never|didn't|did not|no call|not call|not visit|\b(?:call|phone|aaya|visit)\s+nahi\b|\bnahi\s+(?:aaya|kiya|karen|call)\b)|राइडर.*(नहीं|नही)|(?:ரைடர்|ஓட்டுநர்|விநியோகஸ்தர்).*(?:அழைக்கவில்லை|வரவில்லை|வரவில்லைய|தொடர்பு கொள்ளவில்லை)"):
        intent = "fake_attempt_claim"
    elif has(r"\b(address|pincode|landmark|line1)\b|पता|முகவரி") or (
        previous_intent == "address_update" and has(r"\b(city|pin)\b|(?<!\d)\d{5,7}(?!\d)|शहर|நகரம்")
    ):
        intent = "address_update"
        entities = parse_address(text)
        if entities:
            return Extraction(detected_language=language, intent=intent, entities=entities)
        pin_match = re.search(r"(?<!\d)\d{5,7}(?!\d)", text)
        labeled_pin = None if pin_match else re.search(
            r"(?:pincode|pin|postal code|पिनकोड|பின்கோடு)\s*[:=]\s*(\d{1,4}|\d{8,})(?!\d)", text, re.I)
        pin_value = pin_match.group() if pin_match else (labeled_pin.group(1) if labeled_pin else None)
        fields = {}
        for field, aliases in {"line1": "line1|address|पता|முகவரி", "landmark": "landmark|पास|அருகில்",
                               "city": "city|शहर|நகரம்"}.items():
            match = re.search(rf"(?:{aliases})\s*[:=]\s*([^,;\n]+)", text, re.I)
            if match:
                fields[field] = match.group(1).strip()
        if not fields.get("line1"):
            nat = re.search(
                r"(?:(?:change|update)\s+(?:my\s+)?address\s+to|(?:mera|meri)\s+address|मेरा\s+पता|என்\s+முகவரி)\s+"
                r"([^,;\n]+?)(?:[,;]\s*(?:near|landmark|पास|அருகில்)\s*[:=]?\s+([^,;\n]+?))?"
                r"(?:\s+(?:kar\s*do|कर\s*दें|என்று\s+மாற்றவும்))?\s*$",
                text, re.I,
            )
            if nat:
                fields["line1"] = nat.group(1).strip()
                if nat.group(2):
                    fields.setdefault("landmark", nat.group(2).strip())
        if not fields.get("landmark"):
            lm = re.search(r"[,;]\s*(?:near|landmark|पास|அருகில்)\s+([^,;\n]+?)"
                           r"(?:\s+(?:kar\s*do|कर\s*दें|என்று\s+மாற்றவும்))?\s*$", text, re.I)
            if lm:
                fields["landmark"] = lm.group(1).strip()
        entities = {**fields, **({"pincode": pin_value} if pin_value else {})}
    elif has(r"\b(prepaid|pay online|online payment|online pay|upi)\b|ऑनलाइन भुगतान|प्रीपेड|ஆன்லைனில்|ஆன்லைன்"):
        intent = "prepaid"
    elif has(r"\b(rto|return (the |my |it|this)|send back|cancel (it|this|the order|my order|karo)|never ordered|don't want it|dont want it|order hi nahi kiya|wapas (?:le jao|bhej))\b|वापस|रद्द|திருப்பி அனுப்|ரத்து"):
        intent = "rto"
    elif has(r"\b(deliver|delivery|reattempt|retry|reschedule|tomorrow|today|kal|parso|aaj)\b|डिलीवरी|दोबारा|कल|परसों|நாளை|இன்று|மீண்டும்|டெலிவரி|காலை|மதியம்|மாலை") or (
        previous_intent == "reattempt" and has(r"\b(morning|afternoon|evening|subah|dopahar|shaam|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|सुबह|दोपहर|शाम|आज|காலை|மதியம்|மாலை")
    ):
        intent = "reattempt"
        if ambiguous_schedule(text):
            return Extraction(detected_language=language, intent="unknown")
        offset = None
        lower = re.sub(r"\b(?:do din baad|two days later)\b|दो दिन बाद|இரண்டு நாட்கள் கழித்து", "in two days", lower)
        lower = re.sub(r"\b(?:teen din baad|three days later)\b|तीन दिन बाद|மூன்று நாட்கள் கழித்து", "in three days", lower)
        if has(r"day after tomorrow|after tomorrow|\bin\s+(?:2|two)\s+days\b|\bparso\b|परसों|நாளை\s*மறுநாள்"):
            offset = 2
        elif has(r"\bin\s+(?:3|three)\s+days\b"):
            offset = 3
        elif has(r"tomorrow|\bkal\b|कल|நாளை"):
            offset = 1
        elif has(r"today|\baaj\b|आज|இன்று|\bthis\s+(?:morning|afternoon|evening)\b"):
            offset = 0
        else:
            weekdays = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
            today = today_ist()
            for index, weekday in enumerate(weekdays):
                if weekday in lower:
                    candidate = (index - today.weekday()) % 7
                    if 0 <= candidate <= 3:
                        offset = candidate
                    break
        slot = ("morning" if has(r"morning|subah|सुबह|காலை") else
                "afternoon" if has(r"afternoon|dopahar|दोपहर|மதியம்") else
                "evening" if has(r"evening|shaam|शाम|மாலை") else None)
        entities = {k: v for k, v in {"day_offset": offset, "slot": slot}.items() if v is not None}
    return Extraction(detected_language=language, intent=intent, entities=entities)
