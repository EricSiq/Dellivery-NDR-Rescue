"""In-process sandbox substitute for deterministic evaluation and fault injection."""

import json
from copy import deepcopy

import httpx


class MockTMS:
    def __init__(self, shipments=None):
        self.shipments = deepcopy(shipments or {})
        for awb, shipment in self.shipments.items():
            shipment.setdefault("awb", awb)
        self.operations = {}
        self.drop_next_ack = False
        self.wrong_next_slot = False
        self.requests = []
        self.unserviceable_pincodes = set()

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append((request.method, path))
        parts = path.strip("/").split("/")
        if parts[:2] == ["v1", "pincodes"] and len(parts) == 3:
            pin = parts[2]
            valid = len(pin) == 6 and pin.isdigit() and not pin.startswith("0")
            return httpx.Response(200, json={"pincode": pin, "valid": valid,
                                             "serviceable": valid and pin != "999999"
                                             and pin not in self.unserviceable_pincodes})
        if parts[:2] == ["v1", "ndr"]:
            rows = [{"awb": awb, "ndr_id": row["ndr_id"], "reason_code": row["reason_code"],
                     "brand": row.get("brand", ""), "customer": row.get("customer", {}),
                     "attempted_at": row.get("attempted_at")}
                    for awb, row in self.shipments.items()]
            awb = request.url.params.get("awb")
            if awb:
                rows = [row for row in rows if row["awb"] == awb]
            page = int(request.url.params.get("page", 1))
            size = int(request.url.params.get("per_page", 50))
            return httpx.Response(200, json={"data": rows[(page - 1) * size:page * size],
                                             "page": page, "per_page": size, "total": len(rows),
                                             "next_page": page + 1 if page * size < len(rows) else None})
        if len(parts) < 3 or parts[:2] != ["v1", "shipments"]:
            return httpx.Response(404)
        shipment = self.shipments.get(parts[2])
        if shipment is None:
            return httpx.Response(404)
        if request.method == "GET" and len(parts) == 3:
            return httpx.Response(200, json=shipment)
        if request.method != "POST" or len(parts) != 4:
            return httpx.Response(405)
        key = request.headers.get("Idempotency-Key")
        if not key:
            return httpx.Response(400, json={"error": "Missing idempotency key"})
        payload = json.loads(request.content)
        signature = (path, json.dumps(payload, sort_keys=True))
        if key in self.operations:
            previous, result = self.operations[key]
            return httpx.Response(200, json=result) if previous == signature else httpx.Response(409)
        route = parts[3]
        event = None
        if route == "reattempt":
            shipment["status"] = "REATTEMPT_SCHEDULED"
            shipment["next_attempt"] = {field: payload[field] for field in ("date", "slot")}
            if self.wrong_next_slot:
                self.wrong_next_slot = False
                shipment["next_attempt"]["slot"] = "evening" if payload["slot"] != "evening" else "morning"
            event = "REATTEMPT_SCHEDULED"
        elif route == "address":
            shipment["address"] = payload
            event = "ADDRESS_UPDATED"
        elif route == "payment-mode":
            shipment["payment_mode"] = "PREPAID_PENDING"
            shipment["payment_link"] = "https://pay.example.test/" + parts[2]
            event = "PAYMENT_LINK_SENT"
        elif route == "rto":
            shipment["status"] = "RTO_CONFIRMED"
            event = "RTO_CONFIRMED"
        elif route == "opt-out":
            shipment["opted_out"] = True
            event = "CUSTOMER_OPTED_OUT"
        else:
            return httpx.Response(404)
        shipment.setdefault("timeline", []).append({"event": event, "operation_key": key})
        result = deepcopy(shipment)
        self.operations[key] = (signature, result)
        if self.drop_next_ack:
            self.drop_next_ack = False
            raise httpx.ReadTimeout("Injected lost acknowledgment", request=request)
        return httpx.Response(200, json=result)

    def transport(self):
        return httpx.MockTransport(self.handle)
