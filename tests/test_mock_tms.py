import httpx
import pytest

from backend.mock_tms import MockTMS
from backend.tms import RateLimiter, TMSClient, reconcile_write
from backend import tms


@pytest.mark.asyncio
async def test_lost_ack_has_one_remote_effect():
    mock = MockTMS({"AWB1": {"ndr_id": "NDR1", "reason_code": "CUSTOMER_NOT_REACHABLE",
                             "status": "NDR", "next_attempt": None}})
    mock.drop_next_ack = True
    client = TMSClient("https://mock.test", "test", RateLimiter(), mock.transport())
    try:
        status = await reconcile_write(client, "AWB1", "reattempt",
                                       {"date": "2026-12-25", "slot": "morning"}, "key")
        assert status == "SUCCEEDED_RECONCILED"
        assert len(mock.shipments["AWB1"]["timeline"]) == 1
        assert [method for method, _ in mock.requests] == ["POST", "GET"]
    finally:
        await client.close()


@pytest.mark.parametrize("action,payload", [
    ("reattempt", {"date": "2026-12-25", "slot": "morning", "note": "Customer confirmed reattempt"}),
    ("address_update", {"line1": "12 Sample Road", "landmark": "School", "city": "Pune", "pincode": "411021"}),
    ("prepaid", {"mode": "prepaid"}),
    ("rto", {"reason": "Customer confirmed return"}),
    ("opt_out", {}),
])
@pytest.mark.parametrize("fault", ["timeout", "server_error"])
@pytest.mark.parametrize("landed", [False, True])
async def test_every_write_reconciles_before_retry(monkeypatch, action, payload, fault, landed):
    mock = MockTMS({"AWB": {"status": "NDR", "address": {}, "payment_mode": "COD",
                             "opted_out": False, "next_attempt": None}})
    calls = []

    async def transport(request):
        calls.append((request.method, request.headers.get("Idempotency-Key")))
        if request.method == "POST" and len([c for c in calls if c[0] == "POST"]) == 1:
            if landed:
                await mock.handle(request)
            if fault == "timeout":
                raise httpx.ReadTimeout("injected", request=request)
            return httpx.Response(500, json={"error": "injected"})
        return await mock.handle(request)

    async def no_sleep(delay):
        pass

    monkeypatch.setattr(tms.asyncio, "sleep", no_sleep)
    client = TMSClient("https://mock.test", "test", RateLimiter(), httpx.MockTransport(transport))
    try:
        result = await reconcile_write(client, "AWB", action, payload, "same-key")
    finally:
        await client.close()
    assert result == ("SUCCEEDED_RECONCILED" if landed else "SUCCEEDED")
    assert calls == ([("POST", "same-key"), ("GET", None)] if landed else [
        ("POST", "same-key"), ("GET", None), ("POST", "same-key")])
    assert len(mock.shipments["AWB"]["timeline"]) == 1
