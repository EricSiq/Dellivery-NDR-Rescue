"""Tenant-scoped encrypted TMS credential storage and resolution."""
from datetime import datetime, timezone

from fastapi import HTTPException

from backend.config import get_settings
from backend.crypto import decrypt_text, encrypt_text
from backend.store import TenantCredential


def set_tenant_tms_key(sessions, tenant_id: str, raw_tms_key: str, updated_by: str) -> None:
    if not raw_tms_key or not raw_tms_key.strip():
        raise ValueError("TMS API key is required")
    encrypted = encrypt_text(raw_tms_key.strip())
    now = datetime.now(timezone.utc)
    with sessions.begin() as session:
        row = session.get(TenantCredential, tenant_id)
        if row is None:
            session.add(TenantCredential(
                tenant_id=tenant_id,
                tms_api_key_encrypted=encrypted,
                updated_by=updated_by,
                updated_at=now,
            ))
        else:
            row.tms_api_key_encrypted = encrypted
            row.updated_by = updated_by
            row.updated_at = now


def has_tenant_tms_key(sessions, tenant_id: str) -> bool:
    with sessions() as session:
        if session.get(TenantCredential, tenant_id) is not None:
            return True
    settings = get_settings()
    if (settings.auth_mode or "demo").strip().lower() == "demo" and settings.demo_tms_key:
        from backend.eval_api import tenant_id as demo_tid
        return tenant_id == demo_tid(settings.demo_tms_key)
    return False


def resolve_tenant_tms_key(sessions, tenant_id: str) -> str:
    """Resolve the TMS API key for `tenant_id`. Falls back to DEMO_TMS_KEY only in demo mode."""
    with sessions() as session:
        row = session.get(TenantCredential, tenant_id)
        if row is not None:
            return decrypt_text(row.tms_api_key_encrypted)
    settings = get_settings()
    if (settings.auth_mode or "demo").strip().lower() == "demo" and settings.demo_tms_key:
        from backend.eval_api import tenant_id as demo_tid
        if tenant_id == demo_tid(settings.demo_tms_key):
            return settings.demo_tms_key
    raise HTTPException(503, "No TMS credential configured for tenant")
