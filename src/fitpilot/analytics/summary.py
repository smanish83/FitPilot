"""Period summaries: what happened each day, week, month or year."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .. import config, units
from ..store import Store
from .periods import bucket, check_period, resolve_range

CARDIO = {"run", "walk", "hike", "cycle", "swim", "row", "hiit", "orangetheory", "crossfit"}
_AVERAGED = ("steps", "sleep_hours", "resting_hr", "hrv_ms", "stress", "sleep_score")


def summarize(store: Store, period: str = "weekly", start: str | None = None, end: str | None = None) -> dict[str, Any]:
    period = check_period(period)
    start, end = resolve_range(period, start, end, store.date_range()[1])
    system = config.units()
    rows: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "workouts": 0, "active_days": set(), "minutes": 0.0, "distance_m": 0.0,
        "run_distance_m": 0.0, "calories": 0.0, "strength_sets": 0, "by_type": defaultdict(int),
    })
    for w in store.workouts(start, end):
        r = rows[bucket(w["local_date"], period)]
        r["workouts"] += 1
        r["active_days"].add(w["local_date"])
        r["minutes"] += (w.get("duration_s") or 0) / 60.0
        r["distance_m"] += w.get("distance_m") or 0
        r["calories"] += w.get("calories") or 0
        r["by_type"][w["activity_type"]] += 1
        if w["activity_type"] == "run":
            r["run_distance_m"] += w.get("distance_m") or 0
    for s in store.sets(start=start, end=end):
        r = rows[bucket(s["local_date"], period)]
        r["strength_sets"] += 1
        r["active_days"].add(s["local_date"])

    metric_sums: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for metric in _AVERAGED:
        for day, value in store.daily(metric, start, end).items():
            metric_sums[bucket(day, period)][metric].append(value)
            rows[bucket(day, period)]  # make sure the bucket exists

    points = []
    for key in sorted(rows):
        r = rows[key]
        point: dict[str, Any] = {
            "period": key,
            "workouts": r["workouts"],
            "active_days": len(r["active_days"]),
            "training_minutes": round(r["minutes"]),
            "distance": round(units.distance_display(r["distance_m"], system), 1),
            "run_distance": round(units.distance_display(r["run_distance_m"], system), 1),
            "calories": round(r["calories"]),
            "strength_sets": r["strength_sets"],
            "by_type": dict(r["by_type"]),
        }
        for metric, values in metric_sums[key].items():
            name = "avg_" + metric
            point[name] = round(sum(values) / len(values), 0 if metric == "steps" else 1)
            if metric == "steps" and period != "daily":
                point["total_steps"] = round(sum(values))
        points.append(point)
    return {
        "period": period, "start": start, "end": end,
        "distance_unit": units.distance_unit(system), "points": points,
    }
