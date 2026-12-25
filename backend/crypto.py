"""Fernet encryption helpers with MultiFernet key rotation support."""
import json

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fastapi import HTTPException

from backend.config import get_settings


def _parse_keys() -> list[Fernet]:
    settings = get_settings()
    primary = (settings.encryption_key or "").strip()
    if not primary:
        raise HTTPException(503, "Encryption key is not configured")
    raw_keys = [primary] + [
        item.strip() for item in (settings.encryption_previous_keys or "").split(",") if item.strip()
    ]
    ciphers: list[Fernet] = []
    for raw in raw_keys:
        try:
            ciphers.append(Fernet(raw.encode()))
        except (ValueError, TypeError):
            raise HTTPException(503, "Invalid encryption key configuration") from None
    return ciphers


def cipher() -> MultiFernet:
    return MultiFernet(_parse_keys())


def encrypt_text(value: str) -> str:
    return cipher().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_text(token: str) -> str:
    try:
        return cipher().decrypt(token.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeError):
        raise ValueError("Unable to decrypt value") from None


def rotate_token(token: str) -> str:
    """Re-encrypt ciphertext under the current primary key."""
    return cipher().rotate(token.encode("ascii")).decode("ascii")


def seal(value: dict) -> dict:
    return {"encrypted": encrypt_text(json.dumps(value, ensure_ascii=False))}


def unseal(value: dict) -> dict:
    return json.loads(decrypt_text(value["encrypted"]))


def rotate_sealed(value: dict) -> dict:
    if isinstance(value, dict) and isinstance(value.get("encrypted"), str):
        return {"encrypted": rotate_token(value["encrypted"])}
    return value


def validate_encryption_keys(config) -> None:
    primary = (config.encryption_key or "").strip()
    if not primary:
        raise RuntimeError("Hosted mode requires a valid Fernet ENCRYPTION_KEY")
    for raw in [primary, *[k.strip() for k in (config.encryption_previous_keys or "").split(",") if k.strip()]]:
        try:
            Fernet(raw.encode())
        except (ValueError, TypeError):
            raise RuntimeError("Hosted mode requires a valid Fernet ENCRYPTION_KEY") from None
