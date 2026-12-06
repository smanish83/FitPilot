"""Running: how long a mile takes, and how that is changing."""

from __future__ import annotations

from typing import Any

from .. import config, units
from ..store import Store
from .periods import bucket, check_period, resolve_range

# Paces outside this band are GPS glitches or walks logged as runs.
_FASTEST_S_PER_MILE = 3.5 * 60
_SLOWEST_S_PER_MILE = 20 * 60


def run_efforts(
    store: Store, start: str | None = None, end: str | None = None,
    min_distance_miles: float = 1.0, include_treadmill_classes: bool = True,
) -> list[dict[str, Any]]:
    """Every run long enough to give a mile pace, as (date, miles, seconds, pace)."""
    efforts = []
    for w in store.workouts(start=start, end=end):
        distance, duration, kind = None, None, None
        if w["activity_type"] == "run":
            distance, duration, kind = w.get("distance_m"), w.get("duration_s"), "run"
        elif include_treadmill_classes and w["extra"].get("treadmill_distance_m"):
            # Orangetheory treadmill block: includes walking recoveries.
            distance, duration, kind = w["extra"]["treadmill_distance_m"], w["extra"].get("treadmill_moving_s"), "class treadmill"
        if not distance or not duration:
            continue
        miles = units.metres_to_miles(distance)
        if miles < min_distance_miles:
            continue
        pace = duration / miles
        if not (_FASTEST_S_PER_MILE <= pace <= _SLOWEST_S_PER_MILE):
            continue
        efforts.append({
            "date": w["local_date"], "miles": miles, "seconds": duration,
            "pace_s_per_mile": pace, "kind": kind, "source": w["source"],
        })
    return efforts


def mile_progress(
    store: Store, period: str = "weekly", start: str | None = None, end: str | None = None,
    min_distance_miles: float = 1.0,
) -> dict[str, Any]:
    """Average and best mile time per period."""
    period = check_period(period)
    start, end = resolve_range(period, start, end, store.date_range()[1])
    efforts = run_efforts(store, start, end, min_distance_miles)
    buckets: dict[str, dict[str, float]] = {}
    for e in efforts:
        b = buckets.setdefault(bucket(e["date"], period), {"seconds": 0.0, "miles": 0.0, "best": 1e9, "runs": 0})
        b["seconds"] += e["seconds"]
        b["miles"] += e["miles"]
        b["best"] = min(b["best"], e["pace_s_per_mile"])
        b["runs"] += 1

    system = config.units()
    points = []
    for key, b in sorted(buckets.items()):
        avg = b["seconds"] / b["miles"]
        points.append({
            "period": key,
            "avg_mile_seconds": round(avg),
            "avg_mile": units.fmt_duration(avg),
            "best_mile_seconds": round(b["best"]),
            "best_mile": units.fmt_duration(b["best"]),
            "runs": int(b["runs"]),
            "distance": round(units.distance_display(b["miles"] * units.M_PER_MILE, system), 1),
        })

    out: dict[str, Any] = {
        "period": period, "start": start, "end": end,
        "distance_unit": units.distance_unit(system), "points": points,
        "definition": "Mile time = run duration divided by miles run (average pace over the whole run), "
        f"for runs of at least {min_distance_miles:g} mile. It is not a timed all-out mile unless the run was one.",
    }
    if not efforts:
        out["message"] = "No runs with both distance and duration in this window."
        return out
    best = min(efforts, key=lambda e: e["pace_s_per_mile"])
    out["best_effort"] = {
        "date": best["date"], "mile": units.fmt_duration(best["pace_s_per_mile"]),
        "over_miles": round(best["miles"], 2), "source": best["source"],
    }
    if len(points) >= 2:
        first, last = points[0]["avg_mile_seconds"], points[-1]["avg_mile_seconds"]
        delta = last - first
        out["trend"] = {
            "from": points[0]["avg_mile"], "to": points[-1]["avg_mile"],
            "seconds_per_mile_change": delta,
            "direction": "faster" if delta < -2 else "slower" if delta > 2 else "flat",
            "percent": round(-delta / first * 100, 1),
        }
    return out
