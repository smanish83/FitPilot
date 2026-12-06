"""How sleep, stress, HRV and resting heart rate line up with performance.

Method
  1. Give every training day a performance score: how much faster the run was,
     or how much higher the best estimated 1RM was, than your own median over
     the previous six weeks. Comparing with a trailing baseline removes the
     long-term fitness trend, so a year of steady improvement does not
     masquerade as a sleep effect.
  2. Pair each score with last night's sleep, that morning's HRV and resting
     heart rate, and the previous day's stress score.
  3. Report the correlation and the average score on low versus high days.

These are associations in your own data, not proof of cause, and they need a
few dozen paired days before they mean much. The output says so when they don't.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from ..store import Store
from .running import run_efforts
from .strength import e1rm

BASELINE_DAYS = 42
MIN_BASELINE_POINTS = 3
MIN_PAIRS = 8

FACTORS = {
    "sleep_hours": {"label": "Sleep last night (hours)", "lag_days": 0, "higher_is": "more sleep"},
    "hrv_ms": {"label": "HRV that day (ms)", "lag_days": 0, "higher_is": "higher HRV"},
    "resting_hr": {"label": "Resting heart rate that day (bpm)", "lag_days": 0, "higher_is": "higher resting HR"},
    "stress": {"label": "Stress score the day before", "lag_days": 1, "higher_is": "more stress"},
}


def _trailing_scores(series: list[tuple[str, float]], higher_is_better: bool) -> dict[str, float]:
    """Percent better than the median of the previous BASELINE_DAYS."""
    out: dict[str, float] = {}
    for i, (day, value) in enumerate(series):
        cutoff = (date.fromisoformat(day) - timedelta(days=BASELINE_DAYS)).isoformat()
        history = [v for d, v in series[:i] if d >= cutoff]
        if len(history) < MIN_BASELINE_POINTS:
            continue
        base = statistics.median(history)
        if base <= 0:
            continue
        change = (value - base) / base * 100.0
        out[day] = change if higher_is_better else -change
    return out


def performance_scores(store: Store, start: str | None = None, end: str | None = None) -> dict[str, dict[str, Any]]:
    """date -> {score, parts}. Positive = better than your recent normal."""
    parts: dict[str, dict[str, float]] = defaultdict(dict)

    best_pace: dict[str, float] = {}
    for e in run_efforts(store, start, end):
        best_pace[e["date"]] = min(best_pace.get(e["date"], 1e9), e["pace_s_per_mile"])
    for day, score in _trailing_scores(sorted(best_pace.items()), higher_is_better=False).items():
        parts[day]["run"] = score

    by_lift: dict[str, dict[str, float]] = defaultdict(dict)
    for s in store.sets(start=start, end=end):
        est = e1rm(s["weight_kg"], s["reps"])
        if est:
            by_lift[s["exercise"]][s["local_date"]] = max(by_lift[s["exercise"]].get(s["local_date"], 0), est)
    lift_scores: dict[str, list[float]] = defaultdict(list)
    for series in by_lift.values():
        for day, score in _trailing_scores(sorted(series.items()), higher_is_better=True).items():
            lift_scores[day].append(score)
    for day, scores in lift_scores.items():
        parts[day]["strength"] = sum(scores) / len(scores)

    return {
        day: {"score": round(sum(p.values()) / len(p), 2), "parts": {k: round(v, 2) for k, v in p.items()}}
        for day, p in sorted(parts.items())
    }


def _strength_label(r: float) -> str:
    a = abs(r)
    return "negligible" if a < 0.1 else "weak" if a < 0.3 else "moderate" if a < 0.5 else "strong"


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 2) + 0.0 if values else None  # + 0.0 turns -0.0 into 0.0


def _pct(value: float | None) -> str:
    value = round(value or 0.0, 1) + 0.0
    return f"{value:+.1f}%" if value else "0.0%"


def recovery_impact(store: Store, start: str | None = None, end: str | None = None) -> dict[str, Any]:
    scores = performance_scores(store, start, end)
    out: dict[str, Any] = {
        "start": start, "end": end, "training_days_scored": len(scores),
        "score_definition": "Percent better (+) or worse (-) than your own median over the previous "
        f"{BASELINE_DAYS} days: run pace and best estimated 1RM per lift, averaged per day.",
        "factors": [],
        "caveat": "Associations in your own data, not proof of cause. Illness, heat, travel and "
        "training load move both sides.",
    }
    if len(scores) < MIN_PAIRS:
        out["message"] = (
            f"Only {len(scores)} training days could be scored; at least {MIN_PAIRS} are needed. "
            "Scores need runs with distance or lifts with reps, plus a few weeks of history."
        )
        return out

    for metric, meta in FACTORS.items():
        values = store.daily(metric)
        pairs = []
        for day, info in scores.items():
            key = (date.fromisoformat(day) - timedelta(days=meta["lag_days"])).isoformat()
            if key in values:
                pairs.append((values[key], info["score"]))
        factor: dict[str, Any] = {"factor": metric, "label": meta["label"], "paired_days": len(pairs)}
        xs = [p[0] for p in pairs]
        if len(pairs) < MIN_PAIRS or len(set(xs)) < 3:
            factor["enough_data"] = False
            factor["finding"] = f"Not enough paired days yet ({len(pairs)} of {MIN_PAIRS})."
            out["factors"].append(factor)
            continue
        ys = [p[1] for p in pairs]
        r = statistics.correlation(xs, ys)
        cut = statistics.median(xs)
        low = [y for x, y in pairs if x < cut]
        high = [y for x, y in pairs if x >= cut]
        factor.update({
            "enough_data": True,
            "correlation": round(r, 2),
            "strength": _strength_label(r),
            "split_at": round(cut, 1),
            "avg_score_below_split": _mean(low),
            "avg_score_at_or_above_split": _mean(high),
            "confidence": "low" if len(pairs) < 20 else "medium" if len(pairs) < 60 else "higher",
        })
        if factor["strength"] == "negligible":
            factor["finding"] = f"No visible link between {meta['higher_is']} and performance in this data."
        else:
            direction = "better" if r > 0 else "worse"
            gap = abs((_mean(high) or 0) - (_mean(low) or 0))
            name = meta["higher_is"][0].upper() + meta["higher_is"][1:]
            factor["finding"] = (
                f"{name} goes with {direction} performance "
                f"({factor['strength']} link, r = {r:+.2f}, {len(pairs)} days). "
                f"Days at or above {cut:.1f} averaged {_pct(_mean(high))} against {_pct(_mean(low))} below it "
                f"(a {gap:.1f}-point gap)."
            )
        if metric == "sleep_hours":
            bands = {"under 6h": [], "6-7h": [], "7-8h": [], "8h+": []}
            for x, y in pairs:
                band = "under 6h" if x < 6 else "6-7h" if x < 7 else "7-8h" if x < 8 else "8h+"
                bands[band].append(y)
            factor["by_sleep_band"] = [
                {"band": name, "days": len(v), "avg_score": _mean(v)} for name, v in bands.items() if v
            ]
        factor["pairs"] = [{"x": round(x, 2), "score": y} for x, y in pairs]
        out["factors"].append(factor)

    usable = [f for f in out["factors"] if f.get("enough_data") and f["strength"] != "negligible"]
    if usable:
        top = max(usable, key=lambda f: abs(f["correlation"]))
        out["headline"] = top["finding"]
    elif any(f.get("enough_data") for f in out["factors"]):
        out["headline"] = "Sleep, stress, HRV and resting heart rate show no clear link with performance in this data."
    else:
        out["headline"] = "Not enough overlapping recovery and training data yet."
    return out
