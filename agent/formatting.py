"""Formatting helpers for tool output (dates in APP_TIMEZONE, compact JSON)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo


def fmt_dt(value: datetime, tz: str) -> str:
    """Format as `MMM d, yyyy HH:mm` in the given timezone, e.g. `Dec 16, 2026 15:30`."""
    local = value.astimezone(ZoneInfo(tz))
    return f"{local:%b} {local.day}, {local:%Y %H:%M}"


def jsonable(value: Any, tz: str) -> Any:
    """Recursively convert datetimes to formatted strings and drop None values."""
    if isinstance(value, datetime):
        return fmt_dt(value, tz)
    if isinstance(value, dict):
        return {k: jsonable(v, tz) for k, v in value.items() if v is not None}
    if isinstance(value, list | tuple):
        return [jsonable(v, tz) for v in value]
    return value
