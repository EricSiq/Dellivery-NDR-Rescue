from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from zoneinfo import ZoneInfo

reference_date = ContextVar("reference_date", default=None)


def today_ist() -> date:
    return reference_date.get() or datetime.now(ZoneInfo("Asia/Kolkata")).date()


@contextmanager
def fixed_date(value):
    token = reference_date.set(value)
    try:
        yield
    finally:
        reference_date.reset(token)
