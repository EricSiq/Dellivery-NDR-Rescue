"""Helpers for explicit disposable-tenant public checks."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from evals.memory_ab import request_with_retries


def delivery_day():
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    offset = next(n for n in (1, 2, 0) if (today + timedelta(days=n)).weekday() != 6)
    return today, offset, {0: "today", 1: "tomorrow", 2: "day after tomorrow"}[offset]


def unused_ndr_awbs(tms, base, headers, rows, count):
    result = []
    seen = set()
    for row in rows:
        awb = row.get("awb") if isinstance(row, dict) else None
        if not isinstance(awb, str) or not awb or awb in seen:
            continue
        seen.add(awb)
        response = request_with_retries(tms, "GET", base + "/v1/shipments/" + awb, headers=headers)
        response.raise_for_status()
        shipment = response.json()
        if shipment.get("status") == "NDR" and not shipment.get("opted_out"):
            result.append(awb)
            if len(result) == count:
                return result
    raise ValueError("Insufficient unused NDR shipments in the demo tenant")
