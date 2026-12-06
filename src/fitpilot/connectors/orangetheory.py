"""Orangetheory Fitness: UNOFFICIAL and opt-in.

Orangetheory publishes no API. This connector uses the open-source `otf-api`
package, which signs in to the same backend the member app uses, with your own
member email and password. That means:

  * it is not affiliated with or endorsed by Orangetheory and can stop working
    whenever their app changes;
  * automated access may not be permitted by Orangetheory's terms. Enabling it
    is your decision, for your own account;
  * it is read-only here: FitPilot never books, cancels or rates classes.

Enable with FITPILOT_ENABLE_ORANGETHEORY=1 and set OTF_EMAIL / OTF_PASSWORD in
the environment (never in the repository). Install: pip install "fitpilot[orangetheory]".
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .. import config, units
from ..store import Store
from .base import ConnectorError, ImportResult

SOURCE = "orangetheory"
INFO = {
    "kind": "portal",
    "label": "Orangetheory (unofficial, uses your member login)",
    "setup": "pip install 'fitpilot[orangetheory]', set FITPILOT_ENABLE_ORANGETHEORY=1, OTF_EMAIL and "
    "OTF_PASSWORD, then sync(source='orangetheory').",
}


def _metric_seconds(metric: Any) -> float | None:
    """A PerformanceMetric time: prefer the mm:ss display value."""
    if metric is None:
        return None
    display = getattr(metric, "display_value", None)
    if isinstance(display, str) and ":" in display:
        try:
            parts = [float(p) for p in display.split(":")]
            return sum(p * 60 ** i for i, p in enumerate(reversed(parts)))
        except ValueError:
            pass
    value = getattr(metric, "metric_value", None)
    return float(value) if value else None


def _metric_metres(metric: Any) -> float | None:
    """A PerformanceMetric distance, only when its unit is stated."""
    if metric is None or not getattr(metric, "metric_value", None):
        return None
    unit = (getattr(metric, "display_unit", "") or "").lower()
    if unit.startswith("mi"):
        return units.to_metres(float(metric.metric_value), "mi")
    if unit.startswith("km"):
        return units.to_metres(float(metric.metric_value), "km")
    if unit in {"m", "meters", "metres"}:
        return float(metric.metric_value)
    return None


def map_workout(w: Any) -> dict[str, Any]:
    start: datetime = w.otf_class.starts_at
    start_utc = getattr(w.otf_class, "starts_at_utc", None) or start
    if start_utc.tzinfo is None:
        start_utc = start_utc.replace(tzinfo=timezone.utc)
    extra: dict[str, Any] = {"class_name": w.otf_class.name, "splat_points": w.splat_points}
    if w.zone_time_minutes:
        z = w.zone_time_minutes
        extra["zone_minutes"] = {"gray": z.gray, "blue": z.blue, "green": z.green, "orange": z.orange, "red": z.red}
    if w.treadmill_data:
        distance = _metric_metres(w.treadmill_data.total_distance)
        moving = _metric_seconds(w.treadmill_data.moving_time)
        if distance and moving:
            extra["treadmill_distance_m"] = distance
            extra["treadmill_moving_s"] = moving
    return {
        "id": f"{SOURCE}:{w.performance_summary_id}",
        "source": SOURCE,
        "activity_type": "orangetheory",
        "start_time": start_utc.isoformat(),
        "local_date": start.date().isoformat(),
        "duration_s": w.active_time_seconds,
        "calories": w.calories_burned,
        "avg_hr": w.heart_rate.avg_hr if w.heart_rate else None,
        "max_hr": w.heart_rate.peak_hr if w.heart_rate else None,
        "name": w.otf_class.name,
        "extra": extra,
    }


def sync(store: Store, days: int = 30, client: Any = None) -> ImportResult:
    if client is None:
        if not config.flag("FITPILOT_ENABLE_ORANGETHEORY"):
            raise ConnectorError(
                "The Orangetheory connector is unofficial and off by default. "
                "Set FITPILOT_ENABLE_ORANGETHEORY=1 to turn it on (see the README for what that means)."
            )
        if not (os.environ.get("OTF_EMAIL") and os.environ.get("OTF_PASSWORD")):
            raise ConnectorError("Set OTF_EMAIL and OTF_PASSWORD in the environment for the Orangetheory connector.")
        try:
            from otf_api import Otf
        except ImportError as error:
            raise ConnectorError("Install the optional dependency: pip install 'fitpilot[orangetheory]'") from error
        client = Otf()
    end = date.today()
    raw = client.workouts.get_workouts(start_date=end - timedelta(days=days), end_date=end)
    workouts = [map_workout(w) for w in raw]
    daily = [
        (w["local_date"], "splat_points", SOURCE, w["extra"]["splat_points"])
        for w in workouts if w["extra"].get("splat_points") is not None
    ]
    result = ImportResult(SOURCE, workouts=store.add_workouts(workouts), daily_metrics=store.add_daily(daily))
    store.set_state(SOURCE, "last_sync", datetime.now(timezone.utc).isoformat())
    return result
