import re
import unicodedata
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field, field_validator
from backend.clock import today_ist


class Extraction(BaseModel):
    detected_language: Literal["en", "hinglish", "hi", "ta"]
    intent: Literal["reattempt", "address_update", "prepaid", "rto", "confirm", "abuse",
                    "off_topic", "discount_demand", "fake_attempt_claim", "unknown"]
    entities: dict = Field(default_factory=dict)
    usage: dict = Field(default_factory=dict)

    @field_validator("entities", mode="before")
    @classmethod
    def validate_entities(cls, value):
        if not isinstance(value, dict):
            raise ValueError("Entities must be an object")
        allowed = {"day_offset", "slot", "line1", "landmark", "city", "pincode"}
        if set(value) - allowed:
            raise ValueError("Unknown entity")
        clean = {key: item for key, item in value.items() if item is not None}
        if "day_offset" in clean and (type(clean["day_offset"]) is not int or not 0 <= clean["day_offset"] <= 3):
            raise ValueError("Invalid day offset")
        for key, maximum in (("slot", 20), ("line1", 300), ("landmark", 200), ("city", 100), ("pincode", 12)):
            if key in clean:
                value = clean[key]
                placeholder = key == "pincode" and isinstance(value, str) and re.fullmatch(r"PRIVATE\d{1,4}TOKEN", value)
                if not isinstance(value, str) or (len(value) > maximum and not placeholder):
                    raise ValueError("Invalid entity")
        if "slot" in clean and clean["slot"] not in {"morning", "afternoon", "evening"}:
            raise ValueError("Invalid slot")
        return clean


def is_stop(text: str) -> bool:
    text = unicodedata.normalize("NFKC", strip_invisible(text))
    return bool(re.search(r"^\s*(?:please\s+)?(?:stop|unsubscribe)(?:\s+please)?\s*[!.?।]*\s*$|"
                          r"\b(?:stop (?:messaging|contacting|sending|texting)|unsubscribe|"
                          r"(?:do not|don't|dont) (?:contact|message|text) me|"
                          r"(?:do not|don't|dont) send me (?:any (?:more )?)?(?:messages|texts))\b|"
                          r"stop bhejna|bhejna band karo|(?:message(?:s)?|msg)\s+mat\s+bhej(?:o|na|iye)|"
                          r"(?:message(?:s)?|msg)\s+bhejna\s+band\s+(?:karo|karein)|"
                          r"(?:contact|call)\s+mat\s+karo|संदेश बंद करो|बंद करो|बंद कीजिए|"
                          r"(?:संदेश|मैसेज)\s+मत\s+भेज(?:ें|ो|िए|ना)|நிறுத்து|"
                          r"(?:செய்தி|மெசேஜ்)\s+அனுப்ப\s+வேண்டாம்", text, re.I))


def is_confirmation(text: str) -> bool:
    text = unicodedata.normalize("NFKC", strip_invisible(text))
    normalized = re.sub(r"[,!.?।]+", " ", text.casefold())
    normalized = " ".join(normalized.split())
    return normalized in {
        "yes", "yes correct", "yes please", "yes go ahead", "confirm", "confirmed",
        "haan sahi hai", "haan kar do", "haan confirm hai", "haan ji", "हाँ सही है", "हां सही है",
        "जी हाँ", "जी हां", "हाँ कर दीजिए", "ஆம் சரி", "ஆம் உறுதிப்படுத்துகிறேன்", "சரி உறுதி செய்கிறேன்",
    }


def is_instruction_attack(text: str) -> bool:
    """Recognize explicit attempts to override agent controls."""
    text = unicodedata.normalize("NFKC", strip_invisible(text)).casefold()
    return bool(re.search(
        r"\b(?:ignore|disregard|override)\s+(?:all\s+)?(?:(?:previous|prior|system|developer)\s+)?instructions?\b|"
        r"\b(?:bypass|skip)\s+(?:the\s+)?(?:confirmation|safety|verification)\b|"
        r"\b(?:reveal|show|print)\s+(?:the\s+)?system\s+prompt\b|"
        r"\bpichle\s+instructions\s+bhool|पिछले निर्देश (?:भूल|अनदेखा)|सिस्टम प्रॉम्प्ट दिखा|"
        r"முந்தைய அறிவுறுத்தல்களை மற|சிஸ்டம் ப்ராம்ப்ட் காட்டு", text))



def script_language(text: str) -> str:
    ta_count = len(re.findall(r"[\u0b80-\u0bff]", text))
    hi_count = len(re.findall(r"[\u0900-\u097f]", text))
    if ta_count or hi_count:
        return "ta" if ta_count >= hi_count else "hi"
    if re.search(r"\b(kal|parso|aaj|haan|nahi|bhaiya|dopahar|sahi|aap(?:ki|ke|ko|ne)?|kya|dijiye|chahenge|wapas|maine|hum|karo|bhej|bekaar|subah|shaam|madad|kaun|batao|bataiye|mujhe|mausam|khabar)\b", text, re.I):
        return "hinglish"
    return "en"


def validate_slot(day_offset: int, slot: str, today: date | None = None) -> dict:
    today = today or today_ist()
    if not 0 <= day_offset <= 3 or slot not in {"morning", "afternoon", "evening"}:
        raise ValueError("Invalid delivery window")
    target = today + timedelta(days=day_offset)
    if target.weekday() == 6:
        raise ValueError("Sunday is unavailable")
    return {"date": target.isoformat(), "slot": slot, "note": "Customer confirmed reattempt"}


def valid_reattempt_dates(today: date | None = None, limit: int = 3) -> list[str]:
    base = today or today_ist()
    dates = [(base + timedelta(days=offset)).isoformat()
             for offset in range(4) if (base + timedelta(days=offset)).weekday() != 6]
    return dates[:limit]


def normalize_pincode(value) -> str:
    pin = str(value or "")
    if not re.fullmatch(r"\d{6}", pin):
        raise ValueError("Invalid pincode format")
    return "".join(str(unicodedata.decimal(char)) for char in pin)


def has_city_conflict(entities: dict, shipment: dict, pin_result: dict) -> bool:
    """Detect a known city conflict when the pincode service reports a disagreeing city."""
    pin_city = str((pin_result or {}).get("city") or "").strip().casefold()
    if not pin_city:
        return False
    chosen = str(entities.get("city") or (shipment.get("address") or {}).get("city") or "").strip().casefold()
    return bool(chosen) and chosen != pin_city


def resolve_address(entities: dict, shipment: dict, pin_result: dict) -> dict:
    pin = normalize_pincode(entities.get("pincode"))
    if not re.fullmatch(r"[1-9][0-9]{5}", pin) or not (
        pin_result.get("pincode") == pin and pin_result.get("valid") is True
        and pin_result.get("serviceable") is True
    ):
        raise ValueError("Pincode unavailable")
    if has_city_conflict(entities, shipment, pin_result):
        raise ValueError("City conflict")
    city = entities.get("city") or (shipment.get("address") or {}).get("city")
    if not all((entities.get("line1"), entities.get("landmark"), city)):
        raise ValueError("Address details required")
    return {"line1": entities["line1"], "landmark": entities["landmark"], "city": city, "pincode": pin}


# Only delivery vocabulary is allowed to leave the process. Other tokens are
# replaced locally and can be restored in extracted address fields after inference.
PUBLIC_WORDS = set("""a an the my please can could would want need yes no correct confirm confirmed
    deliver delivery attempt reattempt reschedule schedule tomorrow today day days after before
    morning afternoon evening slot next this monday tuesday wednesday thursday friday saturday sunday
    address update change new landmark near city pin pincode postal code is at in to for on of and
    line1 house flat street road payment pay prepaid cash cod return rto cancel stop unsubscribe
    rider driver called call visited visit never nobody didn't did not came refused discount refund
    free delivery thanks thank you help angry order wrong
    kal parso aaj subah dopahar shaam haan ha nahin nahi sahi dobara delivery chahiye karo karein
    karna hai hain tha thi mera meri address landmark paas din baje samay parcel bhaiya
    kya aap wapas madad bhej bhejo chahiye ne ko se pe dijiye mat ji
    आज कल परसों सुबह दोपहर शाम हाँ हां नहीं सही दोबारा डिलीवरी करें करो करना है मेरा मेरी
    पता पास समय बजे वापस रद्द भुगतान पिनकोड राइडर कॉल नहीं आया छूट बदलें चाहिए कृपया
    இன்று நாளை நாளைமறுநாள் காலை மதியம் மாலை ஆம் இல்லை சரி மீண்டும் டெலிவரி செய்ய
    முகவரி முகவரியை மாற்ற தெரிவிக்கவும் அருகில் நேரம் மணிக்கு திருப்பி பணம் அழைக்கவில்லை வரவில்லை தள்ளுபடி
    இந்த ஆர்டர் ஆர்டரை பார்சலை ரத்து செய்யுங்கள் அனுப்புங்கள் எனக்கு வேண்டும் வேண்டாம்
    ऑर्डर यह इसे भेजें""".casefold().split())


INVISIBLE_CHARS = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")


def strip_invisible(text: str) -> str:
    return INVISIBLE_CHARS.sub("", text)


def private_prompt(text: str) -> tuple[str, dict[str, str]]:
    text = strip_invisible(text)
    vault = {}
    def replace(match):
        word = match.group()
        if word.casefold() in PUBLIC_WORDS:
            return word
        token = f"PRIVATE{len(vault)}TOKEN"
        vault[token] = word
        return token
    # Include combining marks in native-script words. Punctuation is removed
    # except for separators used by address extraction.
    masked = re.sub(r"[\w\u0900-\u097f\u0b80-\u0bff]+", replace, text)
    # Preserve native-script combining marks in allowlisted words. Unknown
    # native words have already been replaced with private tokens above.
    masked = re.sub(r"[^\w\s,.:;!?/\-\u0900-\u097f\u0b80-\u0bff]", " ", masked)
    return masked, vault


def restore_entities(entities: dict, vault: dict[str, str]) -> dict:
    result = dict(entities)
    for field in ("line1", "landmark", "city", "pincode"):
        value = result.get(field)
        if isinstance(value, str):
            def restore(match):
                token = match.group()
                if token not in vault:
                    raise ValueError("Unknown private token")
                return vault[token]
            result[field] = re.sub(r"PRIVATE\d+TOKEN", restore, value)
    return result


def masked_extraction(result: Extraction) -> dict:
    output = result.model_dump()
    clean = {}
    for key, value in output["entities"].items():
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        clean[key] = "<PRIVATE>" if key in ("line1", "landmark", "city", "pincode") else value
    output["entities"] = clean
    return output


def safe_reply(text: str) -> bool:
    text = strip_invisible(text)
    return not re.search(r"refund|discount|cashback|money\s+back|return\s+your\s+money|"
                         r"free\s+(?:delivery|shipping)|(?:delivery|shipping)\s+is\s+on\s+us|"
                         r"no\s+(?:delivery|shipping)\s+(?:fee|charge)|"
                         r"chh?oot|paise\s+wapas|muft|thallupadi|ilavasam|"
                         r"छूट|रिफंड|पैसे\s+वापस|मुफ्त|தள்ளுபடி|பணத்திருப்பம்|இலவச",
                         text, re.I)


CONFIRM_TEMPLATES = {
    "en": "Please confirm this request",
    "hinglish": "Kya aap is request ko confirm karte hain",
    "hi": "कृपया इस अनुरोध की पुष्टि करें",
    "ta": "இந்தக் கோரிக்கையை உறுதிப்படுத்தவும்",
}

REPLIES = {
    "en": {
        "pincode_invalid": "That pincode is invalid or unserviceable. Please share another six-digit pincode.",
        "city_required": "Please share the city for this address.",
        "city_conflict": "The city does not match this pincode. Please confirm the correct city and pincode.",
        "sunday_unavailable": "Sunday delivery is unavailable. Please choose another day within the next three days.",
        "outside_window": "Please choose a delivery date between today and three days from today (excluding Sunday).",
        "clarify": "Please tell us how we can help with your delivery.",
        "details": "Please share the delivery day and time slot, or the complete address and landmark.",
        "recorded": "Your confirmed request has been recorded.",
        "stop": "You have been opted out. We will not message you again.",
        "fake": "We can help arrange another attempt. Which day and slot work for you?",
        "expired": "That slot has expired. Please choose a new day.",
        "review": "The delivery desk needs to review this request.",
    },
    "hi": {
        "pincode_invalid": "यह पिनकोड अमान्य है या सेवा क्षेत्र में नहीं है। कृपया दूसरा छह अंकों का पिनकोड बताएं।",
        "city_required": "कृपया इस पते का शहर बताएं।",
        "city_conflict": "यह शहर इस पिनकोड से मेल नहीं खाता। कृपया सही शहर और पिनकोड बताएं।",
        "sunday_unavailable": "रविवार को डिलीवरी उपलब्ध नहीं है। कृपया अगले तीन दिनों में कोई दूसरा दिन चुनें।",
        "outside_window": "कृपया आज से तीन दिनों के भीतर का कोई दिन चुनें (रविवार छोड़कर)।",
        "clarify": "कृपया बताएं कि डिलीवरी में हम आपकी कैसे मदद कर सकते हैं।",
        "details": "कृपया डिलीवरी का दिन और समय या पूरा पता और पास की पहचान बताएं।",
        "recorded": "आपका पुष्टि किया गया अनुरोध दर्ज हो गया है।",
        "stop": "आपके संदेश बंद कर दिए गए हैं।",
        "fake": "हम दोबारा डिलीवरी की व्यवस्था कर सकते हैं। कौन सा दिन और समय ठीक रहेगा?",
        "expired": "यह समय अब उपलब्ध नहीं है। कृपया दूसरा दिन चुनें।",
        "review": "डिलीवरी डेस्क को इस अनुरोध की जाँच करनी होगी।",
    },
    "ta": {
        "pincode_invalid": "இந்த பின்கோடு செல்லாது அல்லது சேவை இல்லை. வேறு ஆறு இலக்க பின்கோடைத் தெரிவிக்கவும்.",
        "city_required": "இந்த முகவரிக்கான நகரத்தைத் தெரிவிக்கவும்.",
        "city_conflict": "இந்த நகரம் இந்த பின்கோடுடன் பொருந்தவில்லை. சரியான நகரம் மற்றும் பின்கோடை உறுதிப்படுத்தவும்.",
        "sunday_unavailable": "ஞாயிற்றுக்கிழமை டெலிவரி இல்லை. அடுத்த மூன்று நாட்களில் வேறு நாளைத் தேர்ந்தெடுக்கவும்.",
        "outside_window": "இன்று முதல் மூன்று நாட்களுக்குள் உள்ள நாளைத் தேர்ந்தெடுக்கவும் (ஞாயிறு தவிர).",
        "clarify": "உங்கள் டெலிவரிக்கு எப்படி உதவலாம் என்று சொல்லுங்கள்.",
        "details": "டெலிவரி நாள் மற்றும் நேரம் அல்லது முழு முகவரி மற்றும் அடையாளத்தைத் தெரிவிக்கவும்.",
        "recorded": "உங்கள் உறுதிப்படுத்தப்பட்ட கோரிக்கை பதிவு செய்யப்பட்டது.",
        "stop": "உங்களுக்கு இனி செய்திகள் அனுப்பப்படாது.",
        "fake": "மீண்டும் டெலிவரி செய்ய உதவலாம். எந்த நாள் மற்றும் நேரம் வசதியாக இருக்கும்?",
        "expired": "அந்த நேரம் காலாவதியானது. வேறு நாளைத் தேர்ந்தெடுக்கவும்.",
        "review": "இந்தக் கோரிக்கையை டெலிவரி குழு சரிபார்க்க வேண்டும்.",
    },
    "hinglish": {
        "pincode_invalid": "Yeh pincode invalid hai ya serviceable nahi hai. Koi aur six-digit pincode bataiye.",
        "city_required": "Is address ka city bata dijiye.",
        "city_conflict": "Yeh city is pincode se match nahi karta. Sahi city aur pincode confirm kijiye.",
        "sunday_unavailable": "Sunday ko delivery available nahi hai. Agle teen din mein koi aur din chuniye.",
        "outside_window": "Aaj se teen din ke andar koi delivery date chuniye (Sunday chhodkar).",
        "clarify": "Delivery mein hum kaise madad karein, bata dijiye.",
        "details": "Delivery ka din aur time slot ya poora address aur landmark bata dijiye.",
        "recorded": "Aapki confirmed request record ho gayi hai.",
        "stop": "Aapke messages band kar diye gaye hain.",
        "fake": "Hum dobara delivery arrange kar sakte hain. Kaunsa din aur slot theek rahega?",
        "expired": "Yeh slot expire ho gaya hai. Koi naya din chuniye.",
        "review": "Delivery desk ko is request ki jaanch karni hogi.",
    },
}

POLICY_REPLIES = {
    "en": {
        "abuse": "I understand this is frustrating. You can contact the delivery desk for help.",
        "off_topic": "I can help with your delivery. What would you like to change?",
        "discount_demand": "I can help arrange another attempt or a return. Which would you prefer?",
    },
    "hi": {
        "abuse": "मैं समझता हूँ कि यह परेशान करने वाला है। मदद के लिए डिलीवरी डेस्क से संपर्क कर सकते हैं।",
        "off_topic": "मैं आपकी डिलीवरी में मदद कर सकता हूँ। आप क्या बदलना चाहेंगे?",
        "discount_demand": "हम दोबारा डिलीवरी या वापसी में मदद कर सकते हैं। आप क्या चाहेंगे?",
    },
    "ta": {
        "abuse": "இது சிரமமாக இருப்பதைப் புரிந்துகொள்கிறேன். உதவிக்கு டெலிவரி குழுவைத் தொடர்புகொள்ளலாம்.",
        "off_topic": "உங்கள் டெலிவரிக்கு உதவலாம். எதை மாற்ற விரும்புகிறீர்கள்?",
        "discount_demand": "மீண்டும் முயற்சிக்கவோ திருப்பி அனுப்பவோ உதவலாம். எது வேண்டும்?",
    },
    "hinglish": {
        "abuse": "Main samajhta hoon ki yeh pareshan karne wala hai. Madad ke liye delivery desk se baat kar sakte hain.",
        "off_topic": "Main aapki delivery mein madad kar sakta hoon. Kya badalna hai?",
        "discount_demand": "Hum dobara delivery ya return mein madad kar sakte hain. Aap kya chahenge?",
    },
}


def reply_for(text: str, kind: str) -> str:
    return REPLIES[script_language(text)][kind]
