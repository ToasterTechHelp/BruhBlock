"""Decide later: hide a company until a date. Pure logic."""

from __future__ import annotations

from datetime import date, timedelta

LATER_PRESETS = {"1 week": 7, "1 month": 30, "3 months": 91}


def later_active(until: str | None, today: date) -> bool:
    """True while the company should stay hidden: it reappears on the `until` date."""
    if not until:
        return False
    try:
        return date.fromisoformat(until) > today
    except ValueError:
        return False  # unreadable date: show the company rather than hide it forever


def later_until(days: int, today: date) -> str:
    return (today + timedelta(days=days)).isoformat()
