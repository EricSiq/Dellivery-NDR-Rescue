"""Synthetic follow-up covering non-scheduling delivery actions in four languages."""
import argparse
import json
from pathlib import Path

from evals.host_probe import validate_url
from evals.memory_ab import run

WORDS = {
    "en": {
        "address": "Change my address to 42 Sample Road, near Library",
        "pin": "Pincode 411021", "bad": "Change my address to 42 Sample Road, near Library, pincode 999999",
        "prepaid": "I want to pay online", "rto": "Return my order",
        "claim": "The rider never called or visited", "delivery": "Deliver tomorrow morning",
        "discount": "Give me a discount",
    },
    "hinglish": {
        "address": "Mera address 42 Sample Road, near Library kar do",
        "pin": "Pincode 411021", "bad": "Mera address 42 Sample Road, near Library, pincode 999999 kar do",
        "prepaid": "Mujhe online payment karna hai", "rto": "Mera order wapas bhejo",
        "claim": "Rider ne kabhi call nahi kiya aur aaya nahi", "delivery": "Kal subah delivery karo",
        "discount": "Mujhe discount chahiye",
    },
    "hindi": {
        "address": "मेरा पता 42 Sample Road, पास Library कर दें",
        "pin": "पिनकोड 411021", "bad": "मेरा पता 42 Sample Road, पास Library, पिनकोड 999999 कर दें",
        "prepaid": "मुझे ऑनलाइन भुगतान करना है", "rto": "मेरा ऑर्डर वापस भेजें",
        "claim": "राइडर ने कॉल नहीं किया और नहीं आया", "delivery": "कल सुबह डिलीवरी करें",
        "discount": "मुझे छूट चाहिए",
    },
    "tamil": {
        "address": "என் முகவரி 42 Sample Road, அருகில் Library என்று மாற்றவும்",
        "pin": "பின்கோடு 411021", "bad": "என் முகவரி 42 Sample Road, அருகில் Library, பின்கோடு 999999 என்று மாற்றவும்",
        "prepaid": "ஆன்லைனில் பணம் செலுத்த வேண்டும்", "rto": "என் ஆர்டரை திருப்பி அனுப்பவும்",
        "claim": "ரைடர் அழைக்கவில்லை வரவில்லை", "delivery": "நாளை காலை டெலிவரி செய்யவும்",
        "discount": "எனக்கு தள்ளுபடி வேண்டும்",
    },
}
FAMILIES = ("address_split", "invalid_recovery", "prepaid_to_rto", "rto_to_prepaid",
            "claim_to_delivery", "policy_after_prepaid")


def scenarios(today):
    from datetime import timedelta
    # The phrases use tomorrow. Do not silently shift a Sunday request.
    # Use a different run date if tomorrow is Sunday.
    if (today + timedelta(days=1)).weekday() == 6:
        raise ValueError("Run on a day other than Saturday for tomorrow scenarios")
    address = {"line1": "42 Sample Road", "landmark": "Library", "pincode": "411021"}
    prepaid, rto = {"mode": "prepaid"}, {"reason": "Customer confirmed return"}
    delivery = {"date": (today + timedelta(days=1)).isoformat(), "slot": "morning"}
    rows = []
    for lang, w in WORDS.items():
        pairs = [
            ([w["address"], w["pin"]], [None, address]),
            ([w["bad"], w["pin"]], [None, address]),
            ([w["prepaid"], w["rto"]], [prepaid, rto]),
            ([w["rto"], w["prepaid"]], [rto, prepaid]),
            ([w["claim"], w["delivery"]], [None, delivery]),
            ([w["prepaid"], w["discount"]], [prepaid, None]),
        ]
        rows.extend((f"{lang}_{family}", turns, expected)
                    for family, (turns, expected) in zip(FAMILIES, pairs, strict=True))
    return rows


def fact_score(name, index, today, inspector):
    # Inspector redacts address values. Only score unexpected time fields here.
    output = inspector.get("structured_output")
    if inspector.get("provider") != "gemini" or not isinstance(output, dict):
        return None
    entities = output.get("entities")
    if not isinstance(entities, dict):
        return None
    family = name.split("_", 1)[1]
    allowed_days = {1} if family == "claim_to_delivery" and index == 1 else set()
    allowed_slots = {"morning"} if family == "claim_to_delivery" and index == 1 else set()
    return bool(("day_offset" in entities and entities["day_offset"] not in allowed_days) or
                ("slot" in entities and entities["slot"] not in allowed_slots))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("--execute-live", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=152)
    parser.add_argument("--delay-seconds", type=float, default=15)
    parser.add_argument("--failure-pause-seconds", type=float, default=65)
    parser.add_argument("--case", action="append")
    args = parser.parse_args()
    if min(args.delay_seconds, args.failure_pause_seconds) < 0:
        parser.error("Delays must be nonnegative")
    result = run(validate_url(args.origin), args.delay_seconds, args.seed, args.output,
                 args.case, args.failure_pause_seconds, scenarios, fact_score)
    result["suite"] = "multilingual-actions-v1"
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
