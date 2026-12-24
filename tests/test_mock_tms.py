import pytest

from backend.mock_tms import MockTMS
from backend.tms import RateLimiter, TMSClient, reconcile_write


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
