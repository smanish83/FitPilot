"""Synthetic data for trying FitPilot before connecting real sources.

Everything is written under the source name 'demo', so it is easy to tell
apart and to remove (clear_source('demo')). The numbers are made up: one year
of a person getting gradually fitter, with performance that responds a little
to sleep, a bench press that stalls at the end, and very little pulling work.
"""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta

from . import units
from .connectors.base import ImportResult
from .store import Store

SOURCE = "demo"


def load(store: Store, days: int = 365, end: date | None = None, seed: int = 7) -> ImportResult:
    rng = random.Random(seed)
    end = end or date.today()
    start = end - timedelta(days=days - 1)
    workouts, sets, daily = [], [], []

    lifts = {
        # name: (start lb, end lb, reps)
        "Back Squat": (185, 245, 5),
        "Deadlift": (225, 305, 5),
        "Bench Press": (135, 170, 5),
        "Overhead Press": (85, 110, 5),
    }
    for i in range(days):
        day = start + timedelta(days=i)
        iso = day.isoformat()
        progress = i / max(1, days - 1)
        weekday = day.weekday()

        sleep = min(9.5, max(4.5, rng.gauss(7.0, 0.9) - (0.6 if weekday in (0, 3) else 0)))
        effect = (sleep - 7.0) * 0.022  # +2.2% performance per extra hour
        stress = min(95, max(5, rng.gauss(38 - (sleep - 7) * 9, 9)))
        daily += [
            (iso, "sleep_hours", SOURCE, round(sleep, 2)),
            (iso, "stress", SOURCE, round(stress)),
            (iso, "hrv_ms", SOURCE, round(rng.gauss(52 + (sleep - 7) * 6 + progress * 6, 5), 1)),
            (iso, "resting_hr", SOURCE, round(rng.gauss(62 - (sleep - 7) * 1.5 - progress * 5, 1.5), 1)),
            (iso, "steps", SOURCE, round(max(1500, rng.gauss(7800 + (2500 if weekday == 5 else 0), 1900)))),
        ]

        if weekday in (1, 3, 5):  # runs
            base_pace = 630 - 95 * progress  # 10:30 -> 8:55 per mile
            pace = base_pace * (1 - effect) * rng.gauss(1.0, 0.018)
            miles = rng.choice([2.0, 3.1, 3.1, 4.0]) + (2.5 if weekday == 5 else 0)
            started = datetime.combine(day, time(6, 45))
            workouts.append({
                "id": f"{SOURCE}:run:{iso}", "source": SOURCE, "activity_type": "run",
                "start_time": started.isoformat(), "local_date": iso,
                "duration_s": round(pace * miles), "distance_m": round(miles * units.M_PER_MILE),
                "calories": round(105 * miles), "avg_hr": round(rng.gauss(152, 5)), "name": "Morning run",
            })

        if weekday in (0, 4):  # strength
            names = ["Back Squat", "Bench Press"] if weekday == 0 else ["Deadlift", "Overhead Press"]
            for name in names:
                lo, hi, reps = lifts[name]
                # Bench press stops progressing for the last ten weeks.
                p = min(progress, 1 - 70 / days) if name == "Bench Press" else progress
                top = (lo + (hi - lo) * p) * (1 + effect * 0.6) * rng.gauss(1.0, 0.008)
                top = units.round_to(top, 5)
                for index, load in enumerate((top * 0.8, top * 0.9, top)):
                    sets.append({
                        "source": SOURCE, "local_date": iso, "exercise": name, "raw_exercise": name,
                        "weight_kg": units.to_kg(units.round_to(load, 5), "lb"), "reps": reps, "set_index": index,
                    })
            if weekday == 4 and i % 28 < 7:  # a little pulling, once a month
                sets.append({
                    "source": SOURCE, "local_date": iso, "exercise": "Barbell Row", "raw_exercise": "Barbell Row",
                    "weight_kg": units.to_kg(115, "lb"), "reps": 8, "set_index": 9,
                })
            workouts.append({
                "id": f"{SOURCE}:lift:{iso}", "source": SOURCE, "activity_type": "strength",
                "start_time": datetime.combine(day, time(17, 30)).isoformat(), "local_date": iso,
                "duration_s": 55 * 60, "calories": 310, "name": "Strength",
            })

        if weekday == 2:  # interval class
            splats = max(0, round(rng.gauss(15 + effect * 120, 4)))
            workouts.append({
                "id": f"{SOURCE}:class:{iso}", "source": SOURCE, "activity_type": "orangetheory",
                "start_time": datetime.combine(day, time(6, 15)).isoformat(), "local_date": iso,
                "duration_s": 55 * 60, "calories": round(rng.gauss(520, 40)), "avg_hr": round(rng.gauss(148, 5)),
                "name": "Orange 60", "extra": {"splat_points": splats},
            })
            daily.append((iso, "splat_points", SOURCE, splats))

    result = ImportResult(SOURCE)
    result.workouts = store.add_workouts(workouts)
    result.strength_sets = store.add_sets(sets)
    result.daily_metrics = store.add_daily(daily)
    result.notes.append("Synthetic demo data. Remove it with clear_source('demo') before using real data.")
    return result
