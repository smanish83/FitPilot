"""Turns analytics results into charts. Used by the MCP tools and the PDF report."""

from __future__ import annotations

from typing import Any

from . import charts, config, units
from .analytics import recovery, running, strength, summary
from .analytics.periods import check_period
from .store import DAILY_METRICS, Store

_PERIOD_WORD = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}


def _short(label: str, period: str) -> str:
    """Compact x-axis labels: '2026-03-02' -> '03-02', '2026-03' stays."""
    return label[5:] if period in ("daily", "weekly") else label


def mile_time(store: Store, period: str = "weekly", start: str | None = None, end: str | None = None) -> tuple[bytes | None, dict[str, Any]]:
    data = running.mile_progress(store, period, start, end)
    points = data["points"]
    if not points:
        return None, data
    png = charts.line_chart(
        [_short(p["period"], data["period"]) for p in points],
        {
            "Average mile": [p["avg_mile_seconds"] for p in points],
            "Best mile": [p["best_mile_seconds"] for p in points],
        },
        title=f"Mile time by {_PERIOD_WORD[data['period']]}",
        subtitle=f"{data['start']} to {data['end']}  ·  minutes:seconds per mile, lower is faster",
        fmt=charts.mmss,
    )
    return png, data


def strength_trend(store: Store, exercise: str, period: str = "monthly", start: str | None = None, end: str | None = None) -> tuple[bytes | None, dict[str, Any]]:
    data = strength.strength_progress(store, exercise, period, start, end)
    points = data["points"]
    if not points:
        return None, data
    png = charts.line_chart(
        [_short(p["period"], data["period"]) for p in points],
        {
            "Estimated 1RM": [p["estimated_1rm"] for p in points],
            "Heaviest lifted": [p["heaviest"] for p in points],
        },
        title=f"{data['exercise']} by {_PERIOD_WORD[data['period']]}",
        subtitle=f"{data['start']} to {data['end']}  ·  {data['unit']}",
        fmt=lambda v: f"{v:,.0f}",
    )
    return png, data


def metric_trend(store: Store, metric: str, period: str = "weekly", start: str | None = None, end: str | None = None) -> tuple[bytes | None, dict[str, Any]]:
    """Any summary column over time: steps, sleep, training minutes, distance ..."""
    period = check_period(period)
    data = summary.summarize(store, period, start, end)
    column = {
        "steps": "avg_steps", "sleep_hours": "avg_sleep_hours", "sleep": "avg_sleep_hours",
        "resting_hr": "avg_resting_hr", "hrv_ms": "avg_hrv_ms", "hrv": "avg_hrv_ms", "stress": "avg_stress",
        "training_minutes": "training_minutes", "minutes": "training_minutes", "workouts": "workouts",
        "distance": "distance", "run_distance": "run_distance", "calories": "calories",
        "strength_sets": "strength_sets", "active_days": "active_days",
    }.get(metric.strip().lower())
    if not column:
        return None, {"error": f"Unknown metric '{metric}'.", "available": [
            "steps", "sleep_hours", "resting_hr", "hrv_ms", "stress", "training_minutes", "workouts",
            "distance", "run_distance", "calories", "strength_sets", "active_days"]}
    points = [p for p in data["points"] if p.get(column) is not None]
    out = {"metric": column, "period": period, "start": data["start"], "end": data["end"],
           "points": [{"period": p["period"], "value": p[column]} for p in points]}
    if not points:
        out["message"] = "No data for this metric in the window."
        return None, out
    titles = {
        "avg_steps": "Average daily steps", "avg_sleep_hours": "Average sleep (hours)",
        "avg_resting_hr": "Average resting heart rate (bpm)", "avg_hrv_ms": "Average HRV (ms)",
        "avg_stress": "Average stress score", "training_minutes": "Training minutes", "workouts": "Workouts",
        "distance": f"Distance ({data['distance_unit']})", "run_distance": f"Run distance ({data['distance_unit']})",
        "calories": "Workout calories", "strength_sets": "Strength sets", "active_days": "Active days",
    }
    labels = [_short(p["period"], period) for p in points]
    values = [p[column] for p in points]
    decimals = column in {"avg_sleep_hours", "distance", "run_distance"}
    fmt = (lambda v: f"{v:,.1f}") if decimals else (lambda v: f"{v:,.0f}")
    subtitle = f"{data['start']} to {data['end']}  ·  by {_PERIOD_WORD[period]}"
    totals = column in {"training_minutes", "workouts", "distance", "run_distance", "calories", "strength_sets", "active_days"}
    if totals:
        png = charts.bar_chart(labels, values, titles[column], subtitle, fmt)
    else:
        png = charts.line_chart(labels, {titles[column]: values}, titles[column], subtitle, fmt)
    return png, out


def recovery_scatter(store: Store, factor: str = "sleep_hours", start: str | None = None, end: str | None = None) -> tuple[bytes | None, dict[str, Any]]:
    data = recovery.recovery_impact(store, start, end)
    match = next((f for f in data["factors"] if f["factor"] == factor and f.get("pairs")), None)
    if not match:
        return None, data
    png = charts.scatter_chart(
        [p["x"] for p in match["pairs"]], [p["score"] for p in match["pairs"]],
        title=f"{match['label']} and performance",
        subtitle=f"{match['paired_days']} training days  ·  r = {match['correlation']:+.2f} ({match['strength']})",
        xlabel=match["label"], ylabel="Performance vs your recent normal (%)",
    )
    return png, data


def describe_metrics() -> dict[str, str]:
    return dict(DAILY_METRICS)


def weight_unit() -> str:
    return units.weight_unit(config.units())
