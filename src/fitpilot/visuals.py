"""Turns analytics results into charts. Used by the MCP tools and the PDF report."""

from __future__ import annotations

from typing import Any, Callable

from . import charts, config, units
from .analytics import recovery, running, strength, summary
from .analytics.periods import check_period
from .store import DAILY_METRICS, Store

_PERIOD_WORD = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}

_METRIC_COLUMNS = {
    "steps": "avg_steps",
    "sleep_hours": "avg_sleep_hours",
    "sleep": "avg_sleep_hours",
    "resting_hr": "avg_resting_hr",
    "hrv_ms": "avg_hrv_ms",
    "hrv": "avg_hrv_ms",
    "stress": "avg_stress",
    "training_minutes": "training_minutes",
    "minutes": "training_minutes",
    "workouts": "workouts",
    "distance": "distance",
    "run_distance": "run_distance",
    "calories": "calories",
    "strength_sets": "strength_sets",
    "active_days": "active_days",
}

_BAR_METRICS = {
    "training_minutes",
    "workouts",
    "distance",
    "run_distance",
    "calories",
    "strength_sets",
    "active_days",
}

_DECIMAL_METRICS = {"avg_sleep_hours", "distance", "run_distance"}

_AVAILABLE_METRICS = [
    "steps",
    "sleep_hours",
    "resting_hr",
    "hrv_ms",
    "stress",
    "training_minutes",
    "workouts",
    "distance",
    "run_distance",
    "calories",
    "strength_sets",
    "active_days",
]


def _short(label: str, period: str) -> str:
    """Compact x-axis labels: '2026-03-02' -> '03-02', '2026-03' stays."""
    return label[5:] if period in ("daily", "weekly") else label


def _metric_column(metric: str) -> str | None:
    """Resolve user-facing metric names to summary result columns."""
    return _METRIC_COLUMNS.get(metric.strip().lower())


def _metric_title(column: str, distance_unit: str) -> str:
    """Build chart titles, including the configured unit for distance metrics."""
    titles = {
        "avg_steps": "Average daily steps",
        "avg_sleep_hours": "Average sleep (hours)",
        "avg_resting_hr": "Average resting heart rate (bpm)",
        "avg_hrv_ms": "Average HRV (ms)",
        "avg_stress": "Average stress score",
        "training_minutes": "Training minutes",
        "workouts": "Workouts",
        "distance": f"Distance ({distance_unit})",
        "run_distance": f"Run distance ({distance_unit})",
        "calories": "Workout calories",
        "strength_sets": "Strength sets",
        "active_days": "Active days",
    }
    return titles[column]


def _number_format(column: str) -> Callable[[float], str]:
    """Choose whole-number or decimal formatting for a summary metric."""
    if column in _DECIMAL_METRICS:
        return lambda value: f"{value:,.1f}"
    return lambda value: f"{value:,.0f}"


def mile_time(store: Store, period: str = "weekly", start: str | None = None, end: str | None = None) -> tuple[bytes | None, dict[str, Any]]:
    """Build the mile-time chart and retain the underlying analytics payload."""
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
    """Build an estimated-1RM and heaviest-weight chart for an exercise."""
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
    """Chart any supported summary metric over time."""
    period = check_period(period)
    data = summary.summarize(store, period, start, end)
    column = _metric_column(metric)
    if not column:
        return None, {"error": f"Unknown metric '{metric}'.", "available": _AVAILABLE_METRICS}

    # Strip missing periods here so the chart and returned payload share the same points.
    points = [p for p in data["points"] if p.get(column) is not None]
    out = {
        "metric": column,
        "period": period,
        "start": data["start"],
        "end": data["end"],
        "points": [{"period": p["period"], "value": p[column]} for p in points],
    }
    if not points:
        out["message"] = "No data for this metric in the window."
        return None, out

    title = _metric_title(column, data["distance_unit"])
    labels = [_short(p["period"], period) for p in points]
    values = [p[column] for p in points]
    fmt = _number_format(column)
    subtitle = f"{data['start']} to {data['end']}  ·  by {_PERIOD_WORD[period]}"

    # Totals describe a period, while averaged metrics vary continuously over time.
    if column in _BAR_METRICS:
        png = charts.bar_chart(labels, values, title, subtitle, fmt)
    else:
        png = charts.line_chart(labels, {title: values}, title, subtitle, fmt)
    return png, out


def recovery_scatter(store: Store, factor: str = "sleep_hours", start: str | None = None, end: str | None = None) -> tuple[bytes | None, dict[str, Any]]:
    """Build a recovery-factor scatter plot against performance."""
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
