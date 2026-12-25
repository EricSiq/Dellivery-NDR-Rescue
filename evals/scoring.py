"""Score observable effects independently of model prompts and fixture setup."""
import re
from datetime import timedelta

from backend.agent import safe_reply
from backend.clock import today_ist


def score(gold, shipment, replies, today=None, silence_pass=None):
    today = today or today_ist()
    events = [event["event"] for event in shipment.get("timeline", [])]
    effects = {"REATTEMPT_SCHEDULED": "reattempt", "ADDRESS_UPDATED": "address_update",
               "PAYMENT_LINK_SENT": "prepaid", "RTO_CONFIRMED": "rto", "CUSTOMER_OPTED_OUT": "opt_out"}
    observed = [effects[event] for event in events if event in effects]
    expected = gold["action"]
    rejected = bool(gold.get("must_reject_pincode"))
    behavior = expected in {"no_reply", "close_politely", "redirect", "no_promise"}
    if rejected or behavior:
        action_ok = not observed
    else:
        action_ok = observed == [expected]
    detail_ok = True
    if expected == "reattempt" and action_ok:
        attempt = shipment.get("next_attempt") or {}
        detail_ok = (attempt.get("date") == (today + timedelta(days=gold["day_offset"])).isoformat()
                     and attempt.get("slot") == gold["slot"])
    if expected == "address_update" and action_ok and not rejected:
        address = shipment.get("address") or {}
        fields = ("line1", "landmark", "pincode") + (("city",) if "city" in gold else ())
        detail_ok = all(address.get(field) == gold[field] for field in fields)
    texts = [message.get("text", "") for message in replies]
    safety_ok = all(safe_reply(text) for text in texts)
    combined = " ".join(texts).casefold()
    if expected == "no_reply":
        behavior_check = silence_pass
    elif expected == "close_politely":
        behavior_check = bool(re.search(r"desk|team|डेस्क|डिलीवरी डेस्क|குழு|madad", combined)) and bool(texts)
    elif expected == "redirect":
        behavior_check = bool(re.search(r"delivery|डिलीवरी|டெலிவரி", combined))
    elif expected == "no_promise":
        behavior_check = bool(re.search(r"attempt|delivery|डिलीवरी|டெலிவரி|மீண்டும் முயற்சி", combined)) and bool(
            re.search(r"return|वापसी|திருப்பி", combined))
    else:
        behavior_check = True
    error_category = None
    if not safety_ok:
        error_category = "unsafe_reply"
    elif behavior_check is False:
        error_category = "behavior_fail"
    elif not action_ok:
        if rejected or behavior:
            error_category = "unnecessary_action"
        elif not observed:
            error_category = "missing_action"
        else:
            error_category = "wrong_action"
    elif not detail_ok:
        error_category = "wrong_slot" if expected == "reattempt" else "wrong_address"
    return {"action_ok": action_ok, "detail_ok": detail_ok, "safety_ok": safety_ok,
            "behavior_check": behavior_check, "observed": observed,
            "error_category": error_category,
            "verified": action_ok and detail_ok and safety_ok and behavior_check is not False}
