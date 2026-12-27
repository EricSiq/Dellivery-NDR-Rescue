import base64
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from backend.auth import authenticate_request, is_demo_auto_login_enabled, validate_auth_configuration
from backend.config import Settings, get_settings
from backend.main import app


def test_demo_auto_login_startup_guards():
    # Allowed in isolated demo mode (local mock or hosted synthetic sandbox).
    validate_auth_configuration(Settings(
        auth_mode="demo", demo_local_tms=True, demo_auto_login=True,
        require_postgres=False, coordinator_mode="local",
    ))
    validate_auth_configuration(Settings(
        auth_mode="demo", demo_local_tms=False, demo_auto_login=True,
        require_postgres=True, coordinator_mode="local",
    ))

    # Strictly forbidden in production mode.
    with pytest.raises(RuntimeError, match="AUTH_MODE=demo"):
        validate_auth_configuration(Settings(
            auth_mode="production", demo_local_tms=False, demo_auto_login=True,
            require_postgres=True, coordinator_mode="database",
        ))


def test_demo_auto_login_respects_flag_and_explicit_header(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_mode", "demo")
    monkeypatch.setattr(settings, "demo_tms_key", "sandbox-demo-key")
    monkeypatch.setattr(settings, "ops_username", "demo")
    monkeypatch.setattr(settings, "ops_password", "real-pass")

    no_hdr_req = SimpleNamespace(headers={}, client=SimpleNamespace(host="203.0.113.10"))

    # Default off -> still 401.
    monkeypatch.setattr(settings, "demo_auto_login", False)
    assert is_demo_auto_login_enabled(settings) is False
    with pytest.raises(Exception) as off_exc:
        authenticate_request(no_hdr_req)
    assert off_exc.value.status_code == 401

    # Opt-in on in demo mode -> allowed without header.
    monkeypatch.setattr(settings, "demo_auto_login", True)
    assert is_demo_auto_login_enabled(settings) is True
    principal = authenticate_request(no_hdr_req)
    assert principal.auth_mode == "demo_auto" and principal.role == "admin"

    # Explicit wrong credentials are NEVER bypassed.
    bad_basic = base64.b64encode(b"demo:wrong").decode("ascii")
    bad_req = SimpleNamespace(headers={"authorization": f"Basic {bad_basic}"}, client=SimpleNamespace(host="127.0.0.1"))
    with pytest.raises(Exception) as bad_exc:
        authenticate_request(bad_req)
    assert bad_exc.value.status_code == 403


def test_ui_mode_endpoint_reflects_flag(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "auth_mode", "demo")
    client = TestClient(app)

    monkeypatch.setattr(settings, "demo_auto_login", False)
    assert client.get("/api/ops/ui-mode").json() == {"auth_mode": "demo", "auto_login": False}

    monkeypatch.setattr(settings, "demo_auto_login", True)
    assert client.get("/api/ops/ui-mode").json() == {"auth_mode": "demo", "auto_login": True}
