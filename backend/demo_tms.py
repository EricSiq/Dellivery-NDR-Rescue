"""Synthetic, process-local TMS for an explicitly enabled offline demo."""
from functools import lru_cache
from datetime import datetime, timedelta, timezone

from backend.mock_tms import MockTMS
from backend.policy import PILOT_BRANDS


@lru_cache
def demo_mock():
    reasons = ("CUSTOMER_NOT_REACHABLE", "ADDRESS_ISSUE", "COD_NOT_READY",
               "CUSTOMER_REFUSED", "FUTURE_DELIVERY_REQUESTED")
    languages = ("en", "hinglish", "hi", "ta")
    shipments = {}
    attempted_at = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    for i in range(20):
        awb = f"DEMO{i + 1:04d}"
        shipments[awb] = {
            "awb": awb, "ndr_id": f"NDR{i + 1:04d}", "brand": PILOT_BRANDS[i % len(PILOT_BRANDS)],
            "reason_code": reasons[i % len(reasons)], "customer": {"preferred_language": languages[i % 4]},
            "attempted_at": attempted_at,
            "status": "NDR", "payment_mode": "COD", "opted_out": False, "next_attempt": None,
            "address": {"line1": "10 Example Road", "landmark": "Example Gate", "city": "Pune", "pincode": "411021"},
            "timeline": [],
        }
    return MockTMS(shipments)
