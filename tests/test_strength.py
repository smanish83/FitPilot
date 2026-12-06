import pytest

from fitpilot import units
from fitpilot.analytics import strength


def test_formulas_match_published_values():
    # Epley: w * (1 + r/30); Brzycki: w * 36 / (37 - r)
    assert strength.epley(100, 5) == pytest.approx(116.67, abs=0.01)
    assert strength.brzycki(100, 5) == pytest.approx(112.5, abs=0.01)
    assert strength.e1rm(100, 5) == pytest.approx((116.67 + 112.5) / 2, abs=0.01)


def test_single_is_its_own_max_and_unusable_sets_give_none():
    assert strength.e1rm(315, 1) == 315
    assert strength.e1rm(100, None) is None
    assert strength.e1rm(100, 20) is None
    assert strength.e1rm(100, 0) is None


@pytest.mark.parametrize("raw, expected", [
    ("back squat", "Back Squat"),
    ("  Barbell BACK Squat (5x5) ", "Back Squat"),
    ("Bench", "Bench Press"),
    ("Strict Press", "Overhead Press"),
    ("Clean & Jerk", "Clean and Jerk"),
    ("Back Squat 1RM", "Back Squat"),
    ("zercher carry", "Zercher Carry"),
])
def test_canonical_exercise(raw, expected):
    assert strength.canonical_exercise(raw) == expected


def test_movement_patterns():
    assert strength.movement_pattern("Deadlift") == "hinge"
    assert strength.movement_pattern("Bench Press") == "push"
    assert strength.movement_pattern("Seated Cable Row") == "pull"
    assert strength.movement_pattern("Walking Lunge") == "squat"
    assert strength.movement_pattern("Farmer Carry") == "other"


def _lift(store, day, name, lb, reps, index=0):
    store.add_sets([{
        "source": "test", "local_date": day, "exercise": name, "weight_kg": units.to_kg(lb, "lb"),
        "reps": reps, "set_index": index,
    }])


def test_current_max_separates_lifted_from_estimated(store):
    _lift(store, "2026-01-10", "Back Squat", 315, 1)       # old tested single
    _lift(store, "2026-11-01", "Back Squat", 275, 5)       # recent work set
    _lift(store, "2026-11-20", "Back Squat", 285, 3)
    result = strength.current_max(store, "squat", recent_days=90)
    lift = result["lifts"][0]
    assert result["unit"] == "lb"
    assert lift["all_time_heaviest"]["weight"] == 315
    assert lift["recent_heaviest"]["weight"] == 285
    assert lift["recent_tested_1rm"] is None            # the single is outside the window
    assert lift["recent_estimated_1rm"] == pytest.approx(315, abs=1)  # 275x5 -> ~315


def test_estimate_max_uses_best_recent_set_and_reports_confidence(store):
    _lift(store, "2026-11-01", "Bench Press", 185, 5)
    _lift(store, "2026-11-08", "Bench Press", 155, 10)
    result = strength.estimate_max(store, "bench")
    assert result["exercise"] == "Bench Press"
    assert result["based_on"]["weight"] == 185 and result["based_on"]["reps"] == 5
    assert result["confidence"] == "high"
    assert result["formula_range"]["brzycki"] <= result["estimated_1rm"] <= result["formula_range"]["epley"]
    loads = {row["percent"]: row["load"] for row in result["training_loads"]}
    assert abs(loads[80] - result["estimated_1rm"] * 0.8) <= 2.5


def test_estimate_max_ignores_sets_without_reps(store):
    store.add_sets([{"source": "t", "local_date": "2026-11-01", "exercise": "Deadlift",
                     "weight_kg": units.to_kg(405, "lb"), "reps": None, "set_index": 0}])
    result = strength.estimate_max(store, "deadlift")
    assert "error" in result
    assert result["heaviest_logged"]["weight"] == 405
    # ...but it still counts as the heaviest load lifted
    assert strength.current_max(store, "deadlift")["lifts"][0]["all_time_heaviest"]["weight"] == 405


def test_estimate_max_unknown_lift_lists_what_exists(store):
    _lift(store, "2026-11-01", "Bench Press", 185, 5)
    result = strength.estimate_max(store, "snatch")
    assert "error" in result and "Bench Press" in result["lifts_with_data"]


def test_estimate_from_set_and_metric_units(monkeypatch):
    result = strength.estimate_from_set(225, 5)
    assert result["estimated_1rm"] == pytest.approx(258, abs=1)
    with pytest.raises(ValueError):
        strength.estimate_from_set(225, 20)
    monkeypatch.setenv("FITPILOT_UNITS", "metric")
    metric = strength.estimate_from_set(100, 5)
    assert metric["unit"] == "kg" and metric["estimated_1rm"] == pytest.approx(114.5, abs=0.5)


def test_strength_progress_by_month(store):
    _lift(store, "2026-09-05", "Back Squat", 225, 5)
    _lift(store, "2026-10-05", "Back Squat", 235, 5)
    _lift(store, "2026-11-05", "Back Squat", 245, 5)
    result = strength.strength_progress(store, "squat", "monthly", "2026-09-01", "2026-11-30")
    assert [p["period"] for p in result["points"]] == ["2026-09", "2026-10", "2026-11"]
    assert [p["heaviest"] for p in result["points"]] == [225, 235, 245]
    assert result["change"]["percent"] > 0
