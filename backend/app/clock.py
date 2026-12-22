from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from backend.app.config import get_settings

IST = ZoneInfo("Asia/Kolkata")

_fixed_now_utc: datetime | None = None


def set_fixed_clock(dt: datetime) -> None:
    global _fixed_now_utc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=IST)
    _fixed_now_utc = dt.astimezone(timezone.utc)


def reset_clock() -> None:
    global _fixed_now_utc
    _fixed_now_utc = None


def now_utc() -> datetime:
    if _fixed_now_utc is not None:
        return _fixed_now_utc
    settings = get_settings()
    if not settings.is_production and settings.fixed_clock_iso:
        dt = datetime.fromisoformat(settings.fixed_clock_iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=IST)
        return dt.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def now_ist() -> datetime:
    return now_utc().astimezone(IST)


def ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
