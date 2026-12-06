"""Strength: current max, estimated one-rep max (1RM), progress per lift.

Two different things are reported and kept apart on purpose:
  * current max   - the heaviest load actually lifted (a fact from the log)
  * estimated 1RM - what a single rep is predicted to be from a multi-rep set
                    (Epley and Brzycki formulas; an estimate, not a tested lift)
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from .. import config, units
from ..store import Store
from .periods import bucket, check_period, resolve_range

# canonical name -> (movement pattern, aliases)
LIFTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "Back Squat": ("squat", ("back squat", "squat", "barbell squat", "barbell back squat", "high bar squat", "low bar squat")),
    "Front Squat": ("squat", ("front squat", "barbell front squat")),
    "Overhead Squat": ("squat", ("overhead squat", "ohs")),
    "Deadlift": ("hinge", ("deadlift", "barbell deadlift", "conventional deadlift")),
    "Sumo Deadlift": ("hinge", ("sumo deadlift",)),
    "Romanian Deadlift": ("hinge", ("romanian deadlift", "rdl")),
    "Bench Press": ("push", ("bench press", "bench", "barbell bench press", "flat barbell bench press", "bench press (barbell)")),
    "Incline Bench Press": ("push", ("incline bench press", "incline bench", "incline barbell bench press")),
    "Overhead Press": ("push", ("overhead press", "shoulder press", "strict press", "press", "military press", "ohp", "barbell shoulder press")),
    "Push Press": ("push", ("push press",)),
    "Push Jerk": ("push", ("push jerk", "jerk", "split jerk")),
    "Barbell Row": ("pull", ("barbell row", "bent over row", "bent-over row", "bent over barbell row", "pendlay row")),
    "Weighted Pull-up": ("pull", ("weighted pull-up", "weighted pull up", "weighted pullup", "weighted chin-up")),
    "Lat Pulldown": ("pull", ("lat pulldown", "lat pull down", "pulldown")),
    "Clean": ("olympic", ("clean", "squat clean")),
    "Power Clean": ("olympic", ("power clean",)),
    "Hang Power Clean": ("olympic", ("hang power clean", "hang clean")),
    "Clean and Jerk": ("olympic", ("clean and jerk", "clean & jerk", "clean + jerk", "c&j")),
    "Snatch": ("olympic", ("snatch", "squat snatch")),
    "Power Snatch": ("olympic", ("power snatch", "hang power snatch")),
    "Thruster": ("squat", ("thruster",)),
    "Hip Thrust": ("hinge", ("hip thrust", "barbell hip thrust")),
    "Leg Press": ("squat", ("leg press",)),
}
_ALIAS = {alias: name for name, (_, aliases) in LIFTS.items() for alias in aliases}
PATTERNS = ("squat", "hinge", "push", "pull", "olympic")
_PATTERN_HINTS = (
    ("squat", ("squat", "lunge", "leg press", "step-up", "step up", "leg extension")),
    ("hinge", ("deadlift", "rdl", "good morning", "hip thrust", "kettlebell swing", "hamstring curl", "leg curl")),
    ("pull", ("row", "pull-up", "pull up", "pullup", "chin", "pulldown", "curl", "face pull")),
    ("push", ("press", "push-up", "push up", "pushup", "dip", "fly", "tricep", "jerk", "raise")),
    ("olympic", ("clean", "snatch")),
)


def canonical_exercise(raw: str) -> str:
    """'  barbell BACK squat (5x5) ' -> 'Back Squat'. Unknown lifts keep their own name."""
    cleaned = re.sub(r"\(.*?\)", " ", raw or "")
    cleaned = re.sub(r"\b\d+\s*(x\s*\d+|rm|rep max|reps?)\b", " ", cleaned, flags=re.I)
    cleaned = re.sub(r"[^a-zA-Z&+\- ]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower()
    if not cleaned:
        return (raw or "Unknown").strip() or "Unknown"
    if cleaned in _ALIAS:
        return _ALIAS[cleaned]
    return " ".join(w.capitalize() for w in cleaned.split())


def movement_pattern(exercise: str) -> str:
    if exercise in LIFTS:
        return LIFTS[exercise][0]
    low = exercise.lower()
    for pattern, hints in _PATTERN_HINTS:
        if any(h in low for h in hints):
            return pattern
    return "other"


# ---------------------------------------------------------------- 1RM maths
def epley(weight: float, reps: int) -> float:
    return weight if reps <= 1 else weight * (1 + reps / 30.0)


def brzycki(weight: float, reps: int) -> float:
    return weight if reps <= 1 else weight * 36.0 / (37.0 - reps)


def e1rm(weight: float, reps: int | None) -> float | None:
    """Estimated 1RM. Mean of Epley and Brzycki for 2-10 reps; None when the set
    cannot support an estimate (unknown reps or more than 12)."""
    if reps is None or reps < 1 or reps > 12:
        return None
    if reps == 1:
        return weight
    if reps > 10:
        return epley(weight, reps)
    return (epley(weight, reps) + brzycki(weight, reps)) / 2.0


def confidence(reps: int) -> str:
    if reps == 1:
        return "tested"
    if reps <= 5:
        return "high"
    if reps <= 10:
        return "medium"
    return "low"


def _disp(kg: float | None, system: str) -> float | None:
    if kg is None:
        return None
    step = 5.0 if system == "imperial" else 2.5
    return units.round_to(units.from_kg(kg, system), step / 5)  # 1 lb / 0.5 kg


def _set_view(s: dict[str, Any], system: str) -> dict[str, Any]:
    return {
        "date": s["local_date"],
        "weight": _disp(s["weight_kg"], system),
        "reps": s["reps"],
        "source": s["source"],
    }


def _today(store: Store) -> date:
    last = store.date_range()[1]
    return date.fromisoformat(last) if last else date.today()


def current_max(store: Store, exercise: str | None = None, recent_days: int = 90) -> dict[str, Any]:
    """Heaviest load actually lifted, per exercise: all-time and in the recent window."""
    system = config.units()
    name = canonical_exercise(exercise) if exercise else None
    sets = store.sets(exercise=name)
    cutoff = (_today(store) - timedelta(days=recent_days)).isoformat()
    by_ex: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in sets:
        by_ex[s["exercise"]].append(s)

    lifts = []
    for ex, rows in by_ex.items():
        heaviest = max(rows, key=lambda s: (s["weight_kg"], s["local_date"]))
        recent = [s for s in rows if s["local_date"] >= cutoff]
        recent_heaviest = max(recent, key=lambda s: (s["weight_kg"], s["local_date"])) if recent else None
        singles = [s for s in recent if s["reps"] == 1]
        est = [(e1rm(s["weight_kg"], s["reps"]), s) for s in recent]
        est = [(v, s) for v, s in est if v is not None]
        best_est = max(est, key=lambda t: t[0]) if est else None
        lifts.append(
            {
                "exercise": ex,
                "pattern": movement_pattern(ex),
                "all_time_heaviest": _set_view(heaviest, system),
                "recent_heaviest": _set_view(recent_heaviest, system) if recent_heaviest else None,
                "recent_tested_1rm": _set_view(max(singles, key=lambda s: s["weight_kg"]), system) if singles else None,
                "recent_estimated_1rm": _disp(best_est[0], system) if best_est else None,
                "recent_estimate_based_on": _set_view(best_est[1], system) if best_est else None,
                "sets_logged": len(rows),
                "last_trained": max(s["local_date"] for s in rows),
            }
        )
    lifts.sort(key=lambda l: -l["sets_logged"])
    return {
        "unit": units.weight_unit(system),
        "recent_window_days": recent_days,
        "lifts": lifts,
        "note": "Heaviest = a load you actually lifted. Estimated 1RM is a formula prediction from a multi-rep set.",
    }


def percent_table(one_rm_kg: float, system: str) -> list[dict[str, Any]]:
    step = 5.0 if system == "imperial" else 2.5
    guide = {95: "1-2 reps", 90: "2-3 reps", 85: "3-5 reps", 80: "5-6 reps", 75: "6-8 reps", 70: "8-10 reps", 60: "10-12 reps"}
    return [
        {"percent": pct, "load": units.round_to(units.from_kg(one_rm_kg, system) * pct / 100, step), "typical_reps": reps}
        for pct, reps in guide.items()
    ]


TEST_PROTOCOL = [
    "Warm up, then 5 reps at about 50% of the estimate and 3 reps at about 70%.",
    "Singles at about 80%, 90% and 95% of the estimate, resting 3-5 minutes between them.",
    "Attempt the estimate. If it moves well, add the smallest plates available and try once more.",
    "Stop at the first rep that slows badly or changes shape. Use a spotter or safety pins; "
    "skip max testing when injured, ill or badly slept.",
]


def estimate_from_set(weight: float, reps: int, unit: str | None = None) -> dict[str, Any]:
    """Estimate a 1RM from one set the user just told us about."""
    system = config.units()
    unit = unit or units.weight_unit(system)
    if reps < 1 or reps > 12:
        raise ValueError("reps must be between 1 and 12 for a usable 1RM estimate")
    kg = units.to_kg(weight, unit)
    estimate = e1rm(kg, reps)
    return {
        "unit": units.weight_unit(system),
        "input": {"weight": weight, "reps": reps, "unit": unit},
        "estimated_1rm": _disp(estimate, system),
        "epley": _disp(epley(kg, reps), system),
        "brzycki": _disp(brzycki(kg, reps), system),
        "confidence": confidence(reps),
        "training_loads": percent_table(estimate, system),
        "how_to_test_it": TEST_PROTOCOL,
    }


def estimate_max(store: Store, exercise: str, window_days: int = 60) -> dict[str, Any]:
    """Best estimated 1RM for a lift from recent logged sets, with the loads to
    train at and a protocol for testing it properly."""
    system = config.units()
    name = canonical_exercise(exercise)
    sets = store.sets(exercise=name)
    if not sets:
        known = [e["exercise"] for e in store.exercises()[:15]]
        return {"exercise": name, "error": "No sets logged for this lift.", "lifts_with_data": known}
    today = _today(store)
    window = window_days
    candidates: list[tuple[float, dict[str, Any]]] = []
    while not candidates and window <= 720:
        cutoff = (today - timedelta(days=window)).isoformat()
        for s in sets:
            if s["local_date"] >= cutoff:
                value = e1rm(s["weight_kg"], s["reps"])
                if value is not None:
                    candidates.append((value, s))
        if not candidates:
            window *= 2
    if not candidates:
        return {
            "exercise": name,
            "error": "Sets are logged but none has a usable rep count (1-12 reps).",
            "heaviest_logged": _set_view(max(sets, key=lambda s: s["weight_kg"]), system),
        }
    value, best = max(candidates, key=lambda t: t[0])
    reps = best["reps"]
    all_time_single = [s for s in sets if s["reps"] == 1]
    return {
        "exercise": name,
        "unit": units.weight_unit(system),
        "estimated_1rm": _disp(value, system),
        "based_on": _set_view(best, system),
        "confidence": confidence(reps),
        "formula_range": {
            "epley": _disp(epley(best["weight_kg"], reps), system),
            "brzycki": _disp(brzycki(best["weight_kg"], reps), system),
        },
        "window_days_used": window,
        "best_tested_single_ever": _set_view(max(all_time_single, key=lambda s: s["weight_kg"]), system) if all_time_single else None,
        "training_loads": percent_table(value, system),
        "how_to_test_it": TEST_PROTOCOL,
        "note": "An estimate from submaximal sets. Estimates from 2-5 reps are the most reliable; "
        "above 10 reps they drift.",
    }


def strength_progress(
    store: Store, exercise: str, period: str = "monthly", start: str | None = None, end: str | None = None
) -> dict[str, Any]:
    system = config.units()
    period = check_period(period)
    name = canonical_exercise(exercise)
    start, end = resolve_range(period, start, end, store.date_range()[1])
    buckets: dict[str, dict[str, float]] = {}
    for s in store.sets(exercise=name, start=start, end=end):
        b = buckets.setdefault(bucket(s["local_date"], period), {"heaviest": 0.0, "e1rm": 0.0, "sets": 0})
        b["heaviest"] = max(b["heaviest"], s["weight_kg"])
        est = e1rm(s["weight_kg"], s["reps"])
        if est:
            b["e1rm"] = max(b["e1rm"], est)
        b["sets"] += 1
    points = [
        {
            "period": k,
            "heaviest": _disp(v["heaviest"], system),
            "estimated_1rm": _disp(v["e1rm"], system) if v["e1rm"] else None,
            "sets": int(v["sets"]),
        }
        for k, v in sorted(buckets.items())
    ]
    change = None
    series = [p["estimated_1rm"] or p["heaviest"] for p in points]
    if len(series) >= 2 and series[0]:
        change = {
            "from": series[0], "to": series[-1],
            "percent": round((series[-1] - series[0]) / series[0] * 100, 1),
        }
    return {
        "exercise": name, "period": period, "start": start, "end": end,
        "unit": units.weight_unit(system), "points": points, "change": change,
    }
