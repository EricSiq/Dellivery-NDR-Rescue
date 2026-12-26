import httpx
import pytest
from cryptography.fernet import Fernet

from backend.config import Settings
from backend.main import validate_hosted_configuration
from evals.host_probe import probe, validate_url


def test_native_whatsapp_webhook_does_not_require_gateway_secret():
    settings = Settings(_env_file=None, messaging_webhooks_enabled=True,
                        channel_provider="whatsapp", whatsapp_phone_id="12345",
                        whatsapp_app_secret="test-only", whatsapp_verify_token="test-only",
                        messaging_webhook_secret="")
    validate_hosted_configuration(settings)
    settings.whatsapp_verify_token = ""
    with pytest.raises(RuntimeError, match="MESSAGING_WEBHOOK_SECRET"):
        validate_hosted_configuration(settings)
    settings.messaging_webhook_secret = "test-only"
    validate_hosted_configuration(settings)


def test_hosted_configuration_requires_durable_database_and_secrets():
    settings = Settings(_env_file=None, require_postgres=True, database_url="sqlite://",
                        ops_password="", demo_tms_key="", encryption_key="")
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        validate_hosted_configuration(settings)
    settings.database_url = "postgresql://localhost/test"
    with pytest.raises(RuntimeError, match="Ops credentials"):
        validate_hosted_configuration(settings)
    settings.ops_password = "test-only"
    settings.demo_tms_key = "test-only"
    with pytest.raises(RuntimeError, match="Fernet"):
        validate_hosted_configuration(settings)
    settings.encryption_key = Fernet.generate_key().decode()
    validate_hosted_configuration(settings)


def test_host_probe_validates_origin_revision_and_eval():
    assert validate_url("https://example.com/") == "https://example.com"
    for url in ("http://example.com", "https://user:pass@example.com", "https://example.com/path"):
        with pytest.raises(ValueError):
            validate_url(url)
    calls = []

    def respond(request):
        calls.append(request)
        if request.url.path == "/health/ready":
            return httpx.Response(200, json={"status": "ready", "revision": "abcdef1234567"})
        return httpx.Response(200, json={"conversation_id": "synthetic", "messages": []})

    with httpx.Client(base_url="https://example.com", transport=httpx.MockTransport(respond)) as client:
        result = probe(client, "abcdef1", "DEMO0001", "secret")
        assert result["revision"] == "abcdef1234567"
        assert len(calls) == 3
        assert "secret" not in str(result)
        with pytest.raises(ValueError, match="revision"):
            probe(client, "1234567")
        calls.clear()
        result = probe(client, "abcdef1", "DEMO0001", "secret", eval_first=True)
        assert calls[0].url.path == "/api/eval/conversations"
        assert calls[-1].url.path == "/api/eval/conversations"
        assert "first_eval_ms" in result and "warm_eval_ms" in result
