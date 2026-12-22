"""All "today" / "N days ago" logic goes through here so containers running in
UTC still count days in the user's timezone."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.config import get_settings


def local_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def now() -> datetime:
    return datetime.now(local_tz())


def local_date(moment: datetime) -> date:
    return moment.astimezone(local_tz()).date()


def days_between(earlier: datetime, later: datetime) -> int:
    """Calendar days between two moments, counted in the local timezone."""
    return (local_date(later) - local_date(earlier)).days
