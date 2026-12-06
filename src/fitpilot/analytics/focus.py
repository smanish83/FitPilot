"""Where to focus next, with example workouts.

Rule-based on purpose: every recommendation states the numbers it came from,
so it can be checked and argued with. The last four weeks are compared with
the four before, and with widely used public-health reference points:
  * 150+ minutes of moderate aerobic activity a week (WHO guideline for adults)
  * muscle-strengthening work on 2+ days a week (WHO guideline for adults)
  * 7+ hours of sleep a night (adult sleep consensus recommendation)

General fitness guidance, not medical advice.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from .. import config, units
from ..store import Store
from .running import run_efforts
from .strength import e1rm, movement_pattern
from .summary import CARDIO

WINDOW_DAYS = 28
_PRIORITY = {"high": 0, "medium": 1, "low": 2}

WORKOUTS: dict[str, list[str]] = {
    "strength_frequency": [
        "Full body A: back squat 3x5, bench press 3x5, barbell row 3x8, plank 3x45s.",
        "Full body B: deadlift 3x5, overhead press 3x5, pull-ups or lat pulldown 3x8, split squat 2x10 each side.",
        "Short on time: 20 minutes, 5 rounds of 5 goblet squats, 5 push-ups, 5 dumbbell rows each side.",
    ],
    "cardio_volume": [
        "Easy aerobic: 30-40 minutes at a pace where you can talk in full sentences (run, bike, row or brisk incline walk).",
        "Intervals: 6 x 2 minutes hard / 2 minutes easy, with 10 minutes easy either side.",
        "Mixed: 10 minutes row + 10 minutes bike + 10 minutes run, all steady.",
    ],
    "run_pace": [
        "Tempo: 10 minutes easy, 20 minutes comfortably hard (you can say a few words, not a sentence), 10 minutes easy.",
        "Speed: 8 x 400 m at a little faster than your best recent mile pace, 90 seconds walk between.",
        "Long easy run: 20-30% longer than your usual run, slow enough to finish feeling you could continue.",
    ],
    "plateau": [
        "Drop to about 85% of your current best set and build back over 4 weeks, adding the smallest plates each week.",
        "Change the rep range for 4 weeks: if you have been doing sets of 5, do 4x8 at about 70%, then return to 5s.",
        "Add one back-off set after your top set: about 10% lighter, as many clean reps as you can.",
    ],
    "pattern_squat": ["Back squat 4x6", "Front squat 3x5", "Walking lunges 3x12 each side", "Goblet squat 3x12"],
    "pattern_hinge": ["Deadlift 3x5", "Romanian deadlift 3x8", "Kettlebell swings 5x15", "Hip thrust 3x10"],
    "pattern_push": ["Bench press 4x6", "Overhead press 3x6", "Dips 3x8", "Push-ups 3 sets close to failure"],
    "pattern_pull": ["Barbell row 4x8", "Pull-ups or lat pulldown 4x6-8", "Single-arm dumbbell row 3x10", "Face pulls 3x15"],
    "sleep": [
        "Keep hard sessions (max lifts, intervals) for days after a full night; do easy aerobic work after a short one.",
        "Hold a fixed wake time for two weeks and move bedtime earlier in 15-minute steps.",
        "Finish intense training at least 3 hours before bed when you can.",
    ],
    "recovery": [
        "Swap one hard session this week for 30 minutes of easy aerobic work.",
        "Deload week: same exercises, about 60% of the usual sets and loads.",
        "20-30 minute walk plus 10 minutes of mobility on rest days.",
    ],
    "steps": [
        "A 10-15 minute walk after two meals a day.",
        "Walk during one phone call or meeting a day.",
        "One longer weekend walk or hike of 60+ minutes.",
    ],
    "consistency": [
        "Three fixed slots a week on the calendar, 30 minutes each; protect the slot, not the workout.",
        "A minimum session for busy days: 10 minutes, one lift or one easy mile, so the habit survives.",
    ],
    "progress": [
        "Add 5 lb to lower-body lifts and 2.5 lb to upper-body lifts when every set of the session was clean.",
        "Test a benchmark every 6-8 weeks: a timed mile and one lift's estimated max.",
    ],
}


def _window(store: Store) -> tuple[date, date, date]:
    last = store.date_range()[1]
    end = date.fromisoformat(last) if last else date.today()
    return end - timedelta(days=2 * WINDOW_DAYS - 1), end - timedelta(days=WINDOW_DAYS - 1), end


def _avg(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def focus_recommendations(store: Store) -> dict[str, Any]:
    prev_start, start, end = _window(store)
    s, e = start.isoformat(), end.isoformat()
    ps, pe = prev_start.isoformat(), (start - timedelta(days=1)).isoformat()
    weeks = WINDOW_DAYS / 7
    system = config.units()
    items: list[dict[str, Any]] = []

    def add(area: str, priority: str, finding: str, evidence: dict[str, Any], why: str, workouts: str) -> None:
        items.append({
            "area": area, "priority": priority, "finding": finding, "evidence": evidence,
            "why": why, "example_workouts": WORKOUTS[workouts],
        })

    workouts = store.workouts(s, e)
    sets = store.sets(start=s, end=e)
    prev_sets = store.sets(start=ps, end=pe)
    if not workouts and not sets:
        return {
            "window": {"start": s, "end": e},
            "focus_areas": [],
            "message": "No training logged in the last four weeks of data. Import or sync a source first.",
        }

    # 1. Strength frequency
    strength_days = {x["local_date"] for x in sets} | {
        w["local_date"] for w in workouts if w["activity_type"] in {"strength", "crossfit"}
    }
    per_week = len(strength_days) / weeks
    if per_week < 2:
        add(
            "Strength frequency", "high" if per_week < 1 else "medium",
            f"Strength work on {per_week:.1f} days a week; the reference point is 2 or more.",
            {"strength_days_last_4_weeks": len(strength_days)},
            "Twice a week is the usual minimum to build or keep muscle and strength.",
            "strength_frequency",
        )

    # 2. Aerobic volume
    cardio_minutes = sum((w.get("duration_s") or 0) for w in workouts if w["activity_type"] in CARDIO) / 60 / weeks
    if cardio_minutes < 150:
        add(
            "Aerobic volume", "high" if cardio_minutes < 75 else "medium",
            f"About {cardio_minutes:.0f} minutes of aerobic training a week; the reference point is 150.",
            {"aerobic_minutes_per_week": round(cardio_minutes)},
            "Aerobic base supports heart health, recovery between sets and every mile time.",
            "cardio_volume",
        )

    # 3. Movement balance
    pattern_sets: dict[str, int] = defaultdict(int)
    for x in sets:
        pattern_sets[movement_pattern(x["exercise"])] += 1
    total_sets = sum(pattern_sets.values())
    if total_sets >= 12:
        for pattern in ("squat", "hinge", "push", "pull"):
            share = pattern_sets.get(pattern, 0) / total_sets
            if share < 0.10:
                add(
                    f"Movement balance: {pattern}", "medium",
                    f"{pattern.capitalize()} movements were {share:.0%} of your logged sets in four weeks.",
                    {"sets_by_pattern": dict(pattern_sets)},
                    "Leaving a basic pattern out limits the lifts around it and raises the odds of overuse elsewhere.",
                    f"pattern_{pattern}",
                )

    # 4. Plateaus
    def best_by_lift(rows: list[dict[str, Any]]) -> dict[str, float]:
        best: dict[str, float] = {}
        days: dict[str, set[str]] = defaultdict(set)
        for x in rows:
            est = e1rm(x["weight_kg"], x["reps"])
            if est:
                best[x["exercise"]] = max(best.get(x["exercise"], 0), est)
                days[x["exercise"]].add(x["local_date"])
        return {k: v for k, v in best.items() if len(days[k]) >= 2}

    now_best, before_best = best_by_lift(sets), best_by_lift(prev_sets)
    stalled = [
        (lift, before_best[lift], value) for lift, value in now_best.items()
        if lift in before_best and value <= before_best[lift] * 1.005
    ]
    if stalled:
        unit = units.weight_unit(system)
        detail = {
            lift: {"previous_4_weeks": round(units.from_kg(a, system)), "last_4_weeks": round(units.from_kg(b, system)), "unit": unit}
            for lift, a, b in stalled[:4]
        }
        add(
            "Strength plateau", "medium",
            "Estimated max has not moved in four weeks on: " + ", ".join(l for l, _, _ in stalled[:4]) + ".",
            detail,
            "Repeating the same loads and reps stops producing adaptation; a small planned change usually restarts it.",
            "plateau",
        )

    # 5. Run pace
    recent_runs, earlier_runs = run_efforts(store, s, e), run_efforts(store, ps, pe)
    if recent_runs and earlier_runs:
        now_pace = sum(r["seconds"] for r in recent_runs) / sum(r["miles"] for r in recent_runs)
        old_pace = sum(r["seconds"] for r in earlier_runs) / sum(r["miles"] for r in earlier_runs)
        if now_pace > old_pace * 1.02:
            add(
                "Run pace", "medium",
                f"Average mile slowed from {units.fmt_duration(old_pace)} to {units.fmt_duration(now_pace)} "
                "between the two four-week blocks.",
                {"previous_avg_mile": units.fmt_duration(old_pace), "recent_avg_mile": units.fmt_duration(now_pace),
                 "recent_runs": len(recent_runs)},
                "One faster session and one longer easy run a week is the usual fix; check sleep and load first.",
                "run_pace",
            )
    elif not recent_runs and earlier_runs:
        add(
            "Run pace", "low",
            "No runs in the last four weeks, after running in the four before.",
            {"runs_previous_4_weeks": len(earlier_runs)},
            "Mile time fades within weeks without running.",
            "run_pace",
        )

    # 6. Sleep
    sleep = list(store.daily("sleep_hours", s, e).values())
    if len(sleep) >= 7 and (_avg(sleep) or 0) < 7:
        short = sum(1 for h in sleep if h < 6)
        add(
            "Sleep", "high" if (_avg(sleep) or 0) < 6 else "medium",
            f"Averaging {_avg(sleep):.1f} hours a night over {len(sleep)} nights; {short} nights under 6 hours.",
            {"avg_sleep_hours": round(_avg(sleep) or 0, 1), "nights_under_6h": short},
            "Sleep is where training turns into fitness. See recovery_impact for how it tracks with your own performance.",
            "sleep",
        )

    # 7. Recovery strain: HRV down and resting HR up together
    hrv_now, hrv_before = _avg(list(store.daily("hrv_ms", s, e).values())), _avg(list(store.daily("hrv_ms", ps, pe).values()))
    rhr_now, rhr_before = _avg(list(store.daily("resting_hr", s, e).values())), _avg(list(store.daily("resting_hr", ps, pe).values()))
    if hrv_now and hrv_before and rhr_now and rhr_before:
        if hrv_now < hrv_before * 0.92 and rhr_now > rhr_before + 2:
            add(
                "Recovery", "high",
                f"HRV fell from {hrv_before:.0f} to {hrv_now:.0f} ms while resting heart rate rose "
                f"from {rhr_before:.0f} to {rhr_now:.0f} bpm.",
                {"hrv_ms": [round(hrv_before), round(hrv_now)], "resting_hr": [round(rhr_before), round(rhr_now)]},
                "Both moving the wrong way together usually means accumulated fatigue, poor sleep, or oncoming illness.",
                "recovery",
            )

    # 8. Daily movement
    steps = list(store.daily("steps", s, e).values())
    if len(steps) >= 7 and (_avg(steps) or 0) < 7000:
        add(
            "Daily movement", "low",
            f"Averaging {_avg(steps):,.0f} steps a day.",
            {"avg_steps": round(_avg(steps) or 0)},
            "Low-intensity movement outside workouts helps recovery and overall energy use; around 7,000+ is a common reference point.",
            "steps",
        )

    # 9. Consistency
    active_days = {w["local_date"] for w in workouts} | {x["local_date"] for x in sets}
    if len(active_days) / weeks < 3:
        add(
            "Consistency", "medium",
            f"Training on {len(active_days) / weeks:.1f} days a week.",
            {"active_days_last_4_weeks": len(active_days)},
            "Frequency drives almost everything else; three short sessions beat one long one.",
            "consistency",
        )

    items.sort(key=lambda i: _PRIORITY[i["priority"]])
    out: dict[str, Any] = {
        "window": {"start": s, "end": e, "compared_with": {"start": ps, "end": pe}},
        "focus_areas": items,
        "note": "General fitness guidance from your logged data, not medical advice. "
        "Check with a clinician before changing training around an injury or health condition.",
    }
    if not items:
        out["message"] = "No gaps flagged in the last four weeks. Keep progressing gradually."
        out["keep_progressing"] = WORKOUTS["progress"]
    return out
