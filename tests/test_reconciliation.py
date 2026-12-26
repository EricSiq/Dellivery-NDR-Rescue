import httpx
import pytest

from backend import tms


@pytest.mark.asyncio
@pytest.mark.parametrize("landed", [True, False])
async def test_ambiguous_write_reads_before_retry(monkeypatch, landed):
    calls = []
    payload = {"date": "2026-12-25", "slot": "morning"}

    class Client:
        async def write(self, awb, action, data, key):
            calls.append(("write", key, data))
            if len(calls) == 1:
                raise httpx.ReadTimeout("lost response")
            return {"status": "REATTEMPT_SCHEDULED", "next_attempt": data}

        async def shipment(self, awb):
            calls.append(("read",))
            return {"status": "REATTEMPT_SCHEDULED" if landed else "NDR",
                    "next_attempt": payload if landed else None,
                    "timeline": [{"event": "REATTEMPT_SCHEDULED", "operation_key": "stable-key"}] if landed else []}

    async def no_sleep(delay):
        pass

    monkeypatch.setattr(tms.asyncio, "sleep", no_sleep)
    result = await tms.reconcile_write(Client(), "AWB", "reattempt", payload, "stable-key")
    assert calls[0][0] == "write"
    assert calls[1][0] == "read"
    if landed:
        assert result == "SUCCEEDED_RECONCILED"
        assert len(calls) == 2
    else:
        assert result == "SUCCEEDED"
        assert calls[2] == calls[0]


@pytest.mark.asyncio
async def test_failed_read_does_not_repeat_write():
    class Client:
        writes = 0

        async def write(self, *args):
            self.writes += 1
            raise httpx.ReadTimeout("lost response")

        async def shipment(self, awb):
            raise httpx.ReadTimeout("read unavailable")

    client = Client()
    with pytest.raises(httpx.ReadTimeout):
        await tms.reconcile_write(client, "AWB", "reattempt", {}, "key")
    assert client.writes == 1


async def test_acknowledged_wrong_slot_is_not_retried():
    class Client:
        writes = 0

        async def write(self, *args):
            self.writes += 1
            return {"status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-25", "slot": "evening"}}

        async def shipment(self, awb):
            return {"status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-25", "slot": "evening"}}

    client = Client()
    with pytest.raises(tms.WriteDiscrepancy) as error:
        await tms.reconcile_write(client, "AWB", "reattempt", {"date": "2026-12-25", "slot": "morning"}, "key")
    assert client.writes == 1
    assert error.value.evidence["observed"]["slot"] == "evening"


async def test_lost_ack_with_wrong_slot_is_not_retried():
    class Client:
        writes = 0

        async def write(self, *args):
            self.writes += 1
            raise httpx.ReadTimeout("lost response")

        async def shipment(self, awb):
            return {"status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-25", "slot": "evening"}}

    client = Client()
    with pytest.raises(tms.WriteDiscrepancy) as error:
        await tms.reconcile_write(client, "AWB", "reattempt", {"date": "2026-12-25", "slot": "morning"}, "key")
    assert client.writes == 1
    assert error.value.evidence["observed"]["slot"] == "evening"
