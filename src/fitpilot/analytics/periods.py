"""Daily / weekly / monthly / yearly bucketing."""

from __future__ import annotations

from datetime import date, timedelta

PERIODS = ("daily", "weekly", "monthly", "yearly")


def check_period(period: str) -> str:
    period = (period or "weekly").strip().lower()
    aliases = {"day": "daily", "week": "weekly", "month": "monthly", "year": "yearly"}
    period = aliases.get(period, period)
    if period not in PERIODS:
        raise ValueError(f"period must be one of {', '.join(PERIODS)}")
    return period


def bucket(day: str, period: str) -> str:
    """Bucket label for an ISO date. Weeks are labelled by their Monday."""
    if period == "daily":
        return day
    if period == "monthly":
        return day[:7]
    if period == "yearly":
        return day[:4]
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def default_range(period: str, last: str | None) -> tuple[str, str]:
    """A sensible default window ending at the most recent data."""
    end = date.fromisoformat(last) if last else date.today()
    span = {"daily": 30, "weekly": 7 * 16, "monthly": 365, "yearly": 365 * 5}[period]
    return (end - timedelta(days=span)).isoformat(), end.isoformat()


def resolve_range(
    period: str, start: str | None, end: str | None, last: str | None
) -> tuple[str, str]:
    d_start, d_end = default_range(period, last)
    return (start or d_start)[:10], (end or d_end)[:10]
