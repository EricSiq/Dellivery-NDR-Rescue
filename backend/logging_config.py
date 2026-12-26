"""Structured JSON logging with correlation IDs and secret/PII redaction."""
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import re

correlation_id_var: ContextVar[str] = ContextVar("correlation_id", default="")

_REDACT_PATTERNS = (
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]{6,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(basic\s+)[A-Za-z0-9+/=]{6,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)((?:api[_-]?key|token|secret|password|authorization)\s*[:=]\s*)['\"]?[^\s'\",;}]+"), r"\1[REDACTED]"),
    (re.compile(r"\bgAAAAA[A-Za-z0-9_\-=]{20,}\b"), "[REDACTED_CIPHERTEXT]"),
    (re.compile(r"\b(?:AIza[0-9A-Za-z_\-]{20,}|gsk_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9_]{20,})\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b(?:\+?\d[\d\s\-]{8,14}\d)\b"), "[REDACTED_NUMBER]"),
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
)

_SAFE_EXTRA_KEYS = (
    "event", "tenant_id", "actor_id", "role", "method", "path", "status_code",
    "duration_ms", "operation", "error_class", "channel", "action", "count",
)


def redact_text(value: str) -> str:
    cleaned = str(value)
    for pattern, replacement in _REDACT_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


class RedactingJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
            "correlation_id": correlation_id_var.get() or None,
        }
        for key in _SAFE_EXTRA_KEYS:
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = redact_text(value) if isinstance(value, str) else value
        if record.exc_info and record.exc_info[0] is not None:
            # Never emit full tracebacks containing local variables or prompts.
            payload["error_class"] = record.exc_info[0].__name__
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(log_format: str = "text") -> None:
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # Access logs include query strings, including the webhook verification token.
    logging.getLogger("uvicorn.access").disabled = True
    if (log_format or "text").strip().lower() != "json":
        return
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingJsonFormatter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
