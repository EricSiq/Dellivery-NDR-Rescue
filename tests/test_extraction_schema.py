import pytest
from pydantic import ValidationError

from backend.agent import Extraction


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
