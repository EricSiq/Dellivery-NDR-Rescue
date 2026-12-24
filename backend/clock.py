from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

reference_date = ContextVar("reference_date", default=None)


def source_timestamp(value):
    """Accept timezone-aware upstream ISO timestamps for SLA measurement."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def today_ist() -> date:
    return reference_date.get() or datetime.now(ZoneInfo("Asia/Kolkata")).date()


@contextmanager
def fixed_date(value):
    token = reference_date.set(value)
    try:
        yield
    finally:
        reference_date.reset(token)
