import pytest
from pydantic import ValidationError

from backend.agent import Extraction, private_prompt, restore_entities


@pytest.mark.parametrize("changes", [
    {"intent": "execute"}, {"detected_language": "invented"},
    {"entities": {"day_offset": 1.5}}, {"entities": {"day_offset": True}},
    {"entities": {"slot": "midnight"}}, {"entities": {"command": "write"}},
    {"entities": {"line1": ["address"]}},
])
def test_invalid_model_output_is_rejected(changes):
    body = {"detected_language": "en", "intent": "reattempt", "entities": {"day_offset": 1, "slot": "morning"}}
    with pytest.raises(ValidationError):
        Extraction(**{**body, **changes})


def test_masked_pincode_survives_schema_and_restores():
    masked, vault = private_prompt("pincode 411021")
    token = masked.split()[-1]
    result = Extraction(detected_language="en", intent="address_update", entities={"pincode": token})
    assert restore_entities(result.entities, vault)["pincode"] == "411021"
    with pytest.raises(ValidationError):
        Extraction(detected_language="en", intent="address_update",
                   entities={"pincode": "1234567890123"})
