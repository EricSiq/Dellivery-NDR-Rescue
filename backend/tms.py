import asyncio
import hashlib
import json
import random
import time
from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx


def retry_after_seconds(response) -> float:
    value = response.headers.get("Retry-After", "")
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            target = parsedate_to_datetime(value)
            return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 0.0


class RateLimiter:
    """Per-key rolling window for a single application process."""

    def __init__(self, limit: int = 25, max_keys: int = 1024):
        self.limit = limit
        self.max_keys = max_keys
        self.windows: dict[str, deque] = {}
        self.lock = asyncio.Lock()
        self.last_sweep = None

    async def acquire(self, key: str, max_wait: float | None = None, background: bool = False):
        fingerprint = hashlib.sha256(key.encode()).hexdigest()
        started = time.monotonic()
        while True:
            async with self.lock:
                now = time.monotonic()
                if fingerprint not in self.windows and len(self.windows) >= self.max_keys:
                    if self.last_sweep is None or now - self.last_sweep >= 60:
                        self.windows = {key: values for key, values in self.windows.items()
                                        if values and now - values[-1] < 60}
                        self.last_sweep = now
                    if len(self.windows) >= self.max_keys:
                        raise httpx.TransportError("TMS credential capacity exhausted")
                window = self.windows.setdefault(fingerprint, deque())
                while window and now - window[0] >= 60:
                    window.popleft()
                # Leave capacity for customer requests and write reconciliation.
                ceiling = max(1, self.limit - 5) if background else self.limit
                if len(window) < ceiling:
                    window.append(now)
                    return
                delay = 60 - (now - window[len(window) - ceiling])
                if max_wait is not None and now - started + delay > max_wait:
                    raise httpx.TransportError("TMS rate limit budget exhausted")
            await asyncio.sleep(delay)


def operation_key(tenant: str, awb: str, ndr_id: str, action: str, payload: dict) -> str:
    canonical = json.dumps([tenant, awb, ndr_id, action, payload], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


class TMSClient:
    def __init__(self, base_url: str, key: str, limiter: RateLimiter, transport=None):
        if transport is None:
            from backend.config import get_settings
            settings = get_settings()
            if settings.demo_local_tms and settings.demo_tms_key and key == settings.demo_tms_key:
                from backend.demo_tms import demo_mock
                transport = demo_mock().transport()
        self.key = key
        self.limiter = limiter
        self.max_rate_wait = 8
        self.background = False
        self.http = httpx.AsyncClient(base_url=base_url, timeout=15, transport=transport)

    async def close(self):
        await self.http.aclose()

    async def request(self, method: str, path: str, **kwargs):
        headers = {"Authorization": f"Bearer {self.key}"}
        headers.update(kwargs.pop("headers", {}))
        attempts = 4 if method == "GET" else 1
        for attempt in range(attempts):
            await self.limiter.acquire(self.key, self.max_rate_wait, self.background)
            try:
                response = await self.http.request(method, path, headers=headers, **kwargs)
                response.raise_for_status()
                try:
                    body = response.json()
                    if not isinstance(body, dict):
                        raise ValueError("Expected object")
                    return body
                except ValueError:
                    raise httpx.ReadError("Invalid TMS response", request=response.request) from None
            except httpx.HTTPStatusError as error:
                status = error.response.status_code
                if status not in {429, 500, 502, 503, 504} or attempt == attempts - 1:
                    raise
                delay = retry_after_seconds(error.response)
                if self.max_rate_wait is not None and delay > self.max_rate_wait:
                    raise
            except httpx.TransportError:
                if attempt == attempts - 1:
                    raise
                delay = 0
            await asyncio.sleep(max(delay, min(2 ** attempt, 8)) + random.uniform(0, 0.25))

    async def shipment(self, awb: str):
        shipment = await self.request("GET", f"/v1/shipments/{awb}")
        if shipment.get("awb") != awb:
            raise httpx.ReadError("TMS shipment identity mismatch")
        return shipment

    async def pincode(self, pin: str):
        return await self.request("GET", f"/v1/pincodes/{pin}")

    async def ndr_pages(self):
        page = 1
        while page:
            result = await self.request("GET", "/v1/ndr", params={"status": "open", "page": page, "per_page": 50})
            yield result["data"]
            page = result.get("next_page")

    async def write(self, awb: str, action: str, payload: dict, key: str):
        routes = {"reattempt": "reattempt", "address_update": "address", "prepaid": "payment-mode",
                  "rto": "rto", "opt_out": "opt-out"}
        return await self.request("POST", f"/v1/shipments/{awb}/{routes[action]}",
                                  json=payload, headers={"Idempotency-Key": key})


_TIMELINE_EVENTS = {
    "reattempt": "REATTEMPT_SCHEDULED",
    "address_update": "ADDRESS_UPDATED",
    "prepaid": "PAYMENT_LINK_SENT",
    "rto": "RTO_CONFIRMED",
    "opt_out": "CUSTOMER_OPTED_OUT",
}


def _timeline_corroborates(
    shipment: dict,
    action: str,
    payload: dict,
    key: str | None = None,
    pre_timeline_count: int | None = None,
) -> bool:
    """Require a matching timeline event (scoped past pre_timeline_count or tagged with key) when timeline is present."""
    if "timeline" not in shipment:
        return key is None
    timeline = shipment.get("timeline")
    if not isinstance(timeline, list):
        return False
    expected = _TIMELINE_EVENTS.get(action)
    if not expected:
        return False
    start = 0
    if pre_timeline_count is not None:
        if len(timeline) <= pre_timeline_count:
            return False
        start = max(0, pre_timeline_count)
    for entry in timeline[start:]:
        if isinstance(entry, str) and entry == expected:
            if key is None:
                return True
            continue
        if isinstance(entry, dict) and entry.get("event") == expected:
            entry_key = entry.get("idempotency_key") or entry.get("operation_key")
            if key and (entry_key is None or str(entry_key) != str(key)):
                continue
            if action == "reattempt":
                if "date" in entry and entry["date"] != payload.get("date"):
                    continue
                if "slot" in entry and entry["slot"] != payload.get("slot"):
                    continue
            return True
    return False


def effect_landed(
    shipment: dict,
    action: str,
    payload: dict,
    *,
    key: str | None = None,
    pre_timeline_count: int | None = None,
) -> bool:
    if not _timeline_corroborates(shipment, action, payload, key=key, pre_timeline_count=pre_timeline_count):
        return False
    return state_matches(shipment, action, payload)


def state_matches(shipment: dict, action: str, payload: dict) -> bool:
    if action == "reattempt":
        attempt = shipment.get("next_attempt") or {}
        return shipment.get("status") == "REATTEMPT_SCHEDULED" and all(
            attempt.get(field) == payload.get(field) for field in ("date", "slot"))
    if action == "address_update":
        address = shipment.get("address") or {}
        return all(address.get(field) == payload.get(field) for field in ("line1", "landmark", "city", "pincode"))
    if action == "prepaid":
        return shipment.get("payment_mode") == "PREPAID_PENDING" and bool(shipment.get("payment_link"))
    if action == "rto":
        return shipment.get("status") == "RTO_CONFIRMED"
    if action == "opt_out":
        return shipment.get("opted_out") is True
    return False


class WriteDiscrepancy(Exception):
    """An acknowledged write has an observable effect that differs from the request."""
    def __init__(self, action, payload, shipment):
        super().__init__("Acknowledged TMS write could not be verified")
        self.evidence = {"action": action}
        if action == "reattempt":
            actual = shipment.get("next_attempt") or {}
            self.evidence.update(
                expected={field: payload.get(field) for field in ("date", "slot")},
                observed={field: actual.get(field) for field in ("date", "slot")})


async def reconcile_write(client: TMSClient, awb: str, action: str, payload: dict, key: str,
                          before_attempt=None, attempts_used: int = 0,
                          pre_timeline_count: int | None = None):
    """Read after ambiguous writes. The caller persists the key and operation first."""
    for attempt in range(attempts_used, 4):
        if before_attempt:
            before_attempt()
        try:
            response = await client.write(awb, action, payload, key)
            if response.get("awb") is not None and response["awb"] != awb:
                raise WriteDiscrepancy(action, payload, {})
            # A successful POST is direct acknowledgment. Operation-key evidence
            # is mandatory when recovering an uncertain outcome.
            if not effect_landed(response, action, payload, key=None, pre_timeline_count=pre_timeline_count):
                response = await client.shipment(awb)
                if not effect_landed(response, action, payload, key=None, pre_timeline_count=pre_timeline_count):
                    raise WriteDiscrepancy(action, payload, response)
            return "SUCCEEDED"
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as error:
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500:
                raise
            shipment = await client.shipment(awb)
            if effect_landed(shipment, action, payload, key=key, pre_timeline_count=pre_timeline_count):
                return "SUCCEEDED_RECONCILED"
            if state_matches(shipment, action, payload):
                # Matching state alone cannot establish which operation caused it.
                raise WriteDiscrepancy(action, payload, shipment) from None
            if action == "reattempt" and (shipment.get("status") == "REATTEMPT_SCHEDULED"
                                          or shipment.get("next_attempt")):
                # An existing booking with a different slot needs review, even
                # when the original response was lost.
                raise WriteDiscrepancy(action, payload, shipment) from None
            if attempt == 3:
                raise
            await asyncio.sleep(min(2 ** attempt, 8) + random.uniform(0, 0.25))
    raise RuntimeError("Write attempt budget exhausted")
