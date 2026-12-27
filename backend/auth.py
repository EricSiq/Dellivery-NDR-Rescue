"""Tenant-scoped authentication and RBAC for demo and production modes."""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import re
import secrets

from fastapi import Depends, HTTPException, Request

from backend.config import get_settings

VALID_ROLES = frozenset({"viewer", "operator", "admin", "service"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:@\-]{1,128}$")


@dataclass(frozen=True)
class Principal:
    actor_id: str
    tenant_id: str
    role: str
    auth_mode: str


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def parse_production_principals(raw_json: str) -> list[dict]:
    if not (raw_json or "").strip():
        raise ValueError("PRODUCTION_PRINCIPALS_JSON must be configured in production mode")
    try:
        parsed = json.loads(raw_json)
    except ValueError:
        raise ValueError("PRODUCTION_PRINCIPALS_JSON is not valid JSON") from None
    if not isinstance(parsed, list) or not parsed:
        raise ValueError("PRODUCTION_PRINCIPALS_JSON must be a non-empty JSON array")
    principals: list[dict] = []
    for entry in parsed:
        if not isinstance(entry, dict):
            raise ValueError("Each principal entry must be an object")
        token_sha = str(entry.get("token_sha256") or "").strip().lower()
        tenant = str(entry.get("tenant_id") or "").strip()
        role = str(entry.get("role") or "").strip().lower()
        actor = str(entry.get("actor_id") or "").strip()
        if not _SHA256_RE.fullmatch(token_sha):
            raise ValueError("Each principal requires a 64-char hex token_sha256")
        if role not in VALID_ROLES:
            raise ValueError(f"Invalid principal role: {role}")
        if not _SAFE_ID_RE.fullmatch(tenant) or not _SAFE_ID_RE.fullmatch(actor):
            raise ValueError("Each principal requires safe tenant_id and actor_id values")
        principals.append({
            "token_sha256": token_sha,
            "tenant_id": tenant,
            "role": role,
            "actor_id": actor,
        })
    return principals


def is_demo_auto_login_enabled(config=None) -> bool:
    """True only when explicitly opted in for an isolated AUTH_MODE=demo sandbox."""
    config = config or get_settings()
    return bool(config.demo_auto_login) and (config.auth_mode or "demo").strip().lower() == "demo"


def validate_auth_configuration(config) -> None:
    mode = (config.auth_mode or "demo").strip().lower()
    if mode not in {"demo", "production"}:
        raise RuntimeError("AUTH_MODE must be 'demo' or 'production'")
    if config.demo_auto_login and mode != "demo":
        raise RuntimeError("DEMO_AUTO_LOGIN requires AUTH_MODE=demo")
    if mode == "production":
        if config.enable_eval_hooks:
            raise RuntimeError("ENABLE_EVAL_HOOKS must be false when AUTH_MODE=production")
        if config.demo_local_tms:
            raise RuntimeError("DEMO_LOCAL_TMS must be false when AUTH_MODE=production")
        if (config.coordinator_mode or "local").strip().lower() != "database":
            raise RuntimeError("COORDINATOR_MODE=database is required when AUTH_MODE=production")
        if not config.require_postgres:
            raise RuntimeError("REQUIRE_POSTGRES=true is required when AUTH_MODE=production")
        try:
            parse_production_principals(config.production_principals_json)
        except ValueError as err:
            raise RuntimeError(str(err)) from None


def _parse_basic_header(header: str) -> tuple[str, str] | None:
    import base64
    if not header.lower().startswith("basic "):
        return None
    try:
        decoded = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8")
    except (ValueError, UnicodeError):
        return None
    username, sep, password = decoded.partition(":")
    if not sep:
        return None
    return username, password


def _parse_bearer_header(header: str) -> str | None:
    if not header.lower().startswith("bearer "):
        return None
    token = header[7:].strip()
    return token or None


@lru_cache(maxsize=4)
def _parse_production_principals_cached(raw_json: str) -> tuple[dict, ...]:
    return tuple(parse_production_principals(raw_json))


def authenticate_request(request: Request) -> Principal:
    settings = get_settings()
    mode = (settings.auth_mode or "demo").strip().lower()
    header = request.headers.get("authorization", "")

    if mode == "production":
        token = _parse_bearer_header(header)
        if not token:
            raise HTTPException(401, "Bearer authentication required")
        try:
            entries = _parse_production_principals_cached(settings.production_principals_json)
        except ValueError:
            raise HTTPException(503, "Production authentication is misconfigured") from None
        candidate = hash_token(token).encode("ascii")
        matched = None
        for entry in entries:
            if secrets.compare_digest(candidate, entry["token_sha256"].encode("ascii")):
                matched = entry
        if matched is None:
            raise HTTPException(403, "Invalid authentication credentials")
        return Principal(
            actor_id=matched["actor_id"],
            tenant_id=matched["tenant_id"],
            role=matched["role"],
            auth_mode="production",
        )

    # Demo mode preserves the existing HTTP Basic contract (403 without browser WWW-Authenticate prompt).
    if not header and is_demo_auto_login_enabled(settings):
        tenant = hashlib.sha256(settings.demo_tms_key.encode("utf-8")).hexdigest() if settings.demo_tms_key else ""
        return Principal(
            actor_id=settings.ops_username or "demo",
            tenant_id=tenant,
            role="admin",
            auth_mode="demo_auto",
        )
    parsed = _parse_basic_header(header)
    if parsed is None:
        raise HTTPException(401, "Not authenticated")
    username, password = parsed
    user_ok = secrets.compare_digest(username.encode("utf-8"), settings.ops_username.encode("utf-8"))
    pass_ok = bool(settings.ops_password) and secrets.compare_digest(
        password.encode("utf-8"), settings.ops_password.encode("utf-8")
    )
    if not (user_ok and pass_ok):
        raise HTTPException(403, "Invalid demo login")
    tenant = hashlib.sha256(settings.demo_tms_key.encode("utf-8")).hexdigest() if settings.demo_tms_key else ""
    return Principal(actor_id=username, tenant_id=tenant, role="admin", auth_mode="demo")


def resolve_tenant(principal: Principal) -> str:
    if not principal.tenant_id:
        raise HTTPException(503, "Configure a disposable demo TMS key")
    return principal.tenant_id


def require_role(*allowed_roles: str):
    allowed = frozenset(allowed_roles)
    if not allowed or not allowed.issubset(VALID_ROLES):
        raise ValueError(f"Invalid role set: {allowed_roles}")

    def dependency(principal: Principal = Depends(authenticate_request)) -> Principal:
        if principal.role not in allowed:
            raise HTTPException(403, "Insufficient role permissions")
        return principal

    return dependency
