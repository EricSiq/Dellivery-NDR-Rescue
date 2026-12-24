from datetime import date

import pytest

from backend.agent import is_stop, mask_text, resolve_address, script_language, validate_slot
from backend.tms import effect_landed, operation_key


def test_language_and_stop():
    assert is_stop("STOP")
    assert is_stop("நிறுத்து")
    assert script_language("हाँ सही है") == "hi"
    assert script_language("நாளை") == "ta"
    assert script_language("parso dopahar") == "hinglish"


def test_slot_boundaries():
    assert validate_slot(1, "morning", date(2026, 12, 24))["date"] == "2026-12-25"
    with pytest.raises(ValueError):
        validate_slot(3, "morning", date(2026, 12, 24))
    with pytest.raises(ValueError):
        validate_slot(4, "morning", date(2026, 12, 24))


def test_address_requires_serviceability_and_city():
    entities = {"line1": "12 Test Road", "landmark": "Gate", "pincode": "411021"}
    shipment = {"address": {"city": "Pune"}}
    pin = {"pincode": "411021", "valid": True, "serviceable": True}
    result = resolve_address(entities, shipment, pin)
    assert result["city"] == "Pune"
    assert effect_landed({"address": result}, "address_update", result)
    with pytest.raises(ValueError):
        resolve_address(entities, shipment, {**pin, "serviceable": False})


def test_operation_identity_and_masking():
    assert operation_key("tenant", "awb", "ndr", "rto", {"a": 1, "b": 2}) == operation_key(
        "tenant", "awb", "ndr", "rto", {"b": 2, "a": 1})
    assert "9876543210" not in mask_text("Call 9876543210 at Test Road", ["Test Road"])
