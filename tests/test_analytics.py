from datetime import date, timedelta

import pytest

from fitpilot import units
from fitpilot.analytics import focus, recovery, running, summary
from fitpilot.analytics.periods import bucket, check_period


def _run(store, day, miles, seconds, source="test", hour=7):
    store.add_workouts([{
        "id": f"{source}:{day}:{hour}", "source": source, "activity_type": "run",
        "start_time": f"{day}T{hour:02d}:00:00", "local_date": day,
        "duration_s": seconds, "distance_m": miles * units.M_PER_MILE,
    }])


def test_periods():
    assert bucket("2026-11-05", "weekly") == "2026-11-02"      # a Thursday -> that week's Monday
    assert bucket("2026-11-05", "monthly") == "2026-11"
    assert bucket("2026-11-05", "yearly") == "2026"
    assert check_period("Month") == "monthly"
    with pytest.raises(ValueError):
        check_period("fortnightly")


def test_mile_time_is_distance_weighted_and_filters_junk(store):
    _run(store, "2026-11-02", 3.0, 30 * 60)        # 10:00 per mile
    _run(store, "2026-11-04", 1.0, 8 * 60)         # 8:00 per mile
    _run(store, "2026-11-05", 0.4, 3 * 60)         # shorter than a mile: ignored
    _run(store, "2026-11-06", 5.0, 5 * 60)         # 1:00 per mile: a GPS glitch, ignored
    result = running.mile_progress(store, "weekly", "2026-11-01", "2026-11-30")
    point = result["points"][0]
    assert point["runs"] == 2
    assert point["avg_mile"] == "9:30"             # 38 minutes over 4 miles, not the mean of 10:00 and 8:00
    assert point["best_mile"] == "8:00"
    assert result["best_effort"]["date"] == "2026-11-04"


def test_mile_time_trend_direction(store):
    _run(store, "2026-09-10", 3.0, 3 * 600)
    _run(store, "2026-10-10", 3.0, 3 * 570)
    _run(store, "2026-11-10", 3.0, 3 * 540)
    result = running.mile_progress(store, "monthly", "2026-09-01", "2026-11-30")
    assert [p["avg_mile"] for p in result["points"]] == ["10:00", "9:30", "9:00"]
    assert result["trend"]["direction"] == "faster"
    assert result["trend"]["seconds_per_mile_change"] == -60 and result["trend"]["percent"] == 10.0


def test_mile_time_with_no_runs_says_so(store):
    result = running.mile_progress(store, "weekly", "2026-11-01", "2026-11-30")
    assert result["points"] == [] and "No runs" in result["message"]


def test_same_run_from_two_sources_is_counted_once(store):
    _run(store, "2026-11-02", 3.0, 1800, source="apple_health")
    _run(store, "2026-11-02", 3.0, 1795, source="strava")           # same session, synced twice
    _run(store, "2026-11-02", 2.0, 1200, source="strava", hour=18)  # a genuine second run that day
    assert len(store.workouts(dedupe=False)) == 3
    assert len(store.workouts()) == 2
    assert running.mile_progress(store, "daily", "2026-11-02", "2026-11-02")["points"][0]["runs"] == 2


def test_daily_metric_takes_one_source_per_day(store, monkeypatch):
    store.add_daily([("2026-11-01", "steps", "apple_health", 9000), ("2026-11-02", "steps", "apple_health", 8000),
                     ("2026-11-01", "steps", "samsung_health", 7000), ("2026-11-03", "steps", "samsung_health", 6000)])
    # Default: the source with more history wins where both exist; gaps are filled from the other.
    assert store.daily("steps") == {"2026-11-01": 9000, "2026-11-02": 8000, "2026-11-03": 6000}
    monkeypatch.setenv("FITPILOT_SOURCE_PRIORITY", "samsung_health")
    assert store.daily("steps")["2026-11-01"] == 7000


def test_summary_rollup(store):
    _run(store, "2026-11-02", 3.0, 1800)
    _run(store, "2026-11-04", 2.0, 1200)
    store.add_sets([{"source": "t", "local_date": "2026-11-03", "exercise": "Back Squat", "weight_kg": 100, "reps": 5, "set_index": 0}])
    store.add_daily([("2026-11-02", "steps", "t", 8000), ("2026-11-03", "steps", "t", 10000), ("2026-11-02", "sleep_hours", "t", 7.5)])
    week = summary.summarize(store, "weekly", "2026-11-02", "2026-11-08")["points"][0]
    assert week["workouts"] == 2 and week["active_days"] == 3 and week["training_minutes"] == 50
    assert week["run_distance"] == 5.0 and week["strength_sets"] == 1
    assert week["avg_steps"] == 9000 and week["total_steps"] == 18000 and week["avg_sleep_hours"] == 7.5
    year = summary.summarize(store, "yearly", "2026-01-01", "2026-12-31")["points"]
    assert [p["period"] for p in year] == ["2026"]


def test_recovery_finds_the_sleep_effect_built_into_the_demo(demo_store):
    result = recovery.recovery_impact(demo_store)
    sleep = next(f for f in result["factors"] if f["factor"] == "sleep_hours")
    assert sleep["enough_data"] and sleep["correlation"] > 0.4
    assert sleep["avg_score_at_or_above_split"] > sleep["avg_score_below_split"]
    bands = {b["band"]: b["avg_score"] for b in sleep["by_sleep_band"]}
    assert bands["8h+"] > bands["under 6h"]
    assert "More sleep goes with better performance" in result["headline"]
    assert "not proof of cause" in result["caveat"]


def test_recovery_does_not_mistake_a_fitness_trend_for_a_sleep_effect(store):
    """Pace improves steadily all year and sleep also drifts up, but day to day they
    are unrelated. A naive correlation is strong; the trailing baseline removes it."""
    import random
    import statistics

    rng = random.Random(3)
    start = date(2026, 1, 1)
    sleeps, paces = [], []
    for i in range(0, 300, 2):
        day = (start + timedelta(days=i)).isoformat()
        sleep = 6.5 + i / 300 + rng.gauss(0, 0.15)       # drifts up over the year
        pace = 600 - i * 0.3 + rng.gauss(0, 4)           # gets faster over the year, independently
        _run(store, day, 3.0, 3 * pace)
        store.add_daily([(day, "sleep_hours", "t", sleep)])
        sleeps.append(sleep)
        paces.append(-pace)
    assert statistics.correlation(sleeps, paces) > 0.7   # what a naive analysis would report
    sleep = next(f for f in recovery.recovery_impact(store)["factors"] if f["factor"] == "sleep_hours")
    assert sleep["enough_data"] and abs(sleep["correlation"]) < 0.25


def test_recovery_admits_when_there_is_too_little_data(store):
    _run(store, "2026-11-02", 3.0, 1800)
    result = recovery.recovery_impact(store)
    assert result["training_days_scored"] == 0 and "at least" in result["message"]


def test_focus_flags_what_the_demo_was_built_to_show(demo_store):
    result = focus.focus_recommendations(demo_store)
    areas = {item["area"]: item for item in result["focus_areas"]}
    assert "Movement balance: pull" in areas                       # almost no pulling work
    assert "Bench Press" in areas["Strength plateau"]["finding"]   # bench stalls for the last ten weeks
    for item in result["focus_areas"]:
        assert item["evidence"] and item["why"] and len(item["example_workouts"]) >= 2
    assert "not medical advice" in result["note"]


def test_focus_low_volume_and_empty_store(store):
    assert "No training logged" in focus.focus_recommendations(store)["message"]
    _run(store, "2026-11-28", 2.0, 1200)
    areas = {i["area"]: i for i in focus.focus_recommendations(store)["focus_areas"]}
    assert areas["Strength frequency"]["priority"] == "high"
    assert areas["Aerobic volume"]["priority"] == "high"
    assert "Consistency" in areas
