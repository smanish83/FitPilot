import zipfile

import pytest

from fitpilot import connectors, units
from fitpilot.connectors import ConnectorError

APPLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<HealthData locale="en_US">
 <ExportDate value="2026-11-30 08:00:00 -0600"/>
 <Record type="HKQuantityTypeIdentifierStepCount" sourceName="iPhone" unit="count" startDate="2026-11-01 08:00:00 -0600" endDate="2026-11-01 08:10:00 -0600" value="4000"/>
 <Record type="HKQuantityTypeIdentifierStepCount" sourceName="iPhone" unit="count" startDate="2026-11-01 12:00:00 -0600" endDate="2026-11-01 12:10:00 -0600" value="2000"/>
 <Record type="HKQuantityTypeIdentifierStepCount" sourceName="Apple Watch" unit="count" startDate="2026-11-01 08:00:00 -0600" endDate="2026-11-01 20:00:00 -0600" value="9500"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Apple Watch" startDate="2026-10-31 23:00:00 -0600" endDate="2026-11-01 02:30:00 -0600" value="HKCategoryValueSleepAnalysisAsleepCore"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Apple Watch" startDate="2026-11-01 02:30:00 -0600" endDate="2026-11-01 06:30:00 -0600" value="HKCategoryValueSleepAnalysisAsleepDeep"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Apple Watch" startDate="2026-11-01 06:30:00 -0600" endDate="2026-11-01 07:00:00 -0600" value="HKCategoryValueSleepAnalysisAwake"/>
 <Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="iPhone" startDate="2026-10-31 22:30:00 -0600" endDate="2026-11-01 07:00:00 -0600" value="HKCategoryValueSleepAnalysisInBed"/>
 <Record type="HKQuantityTypeIdentifierRestingHeartRate" sourceName="Apple Watch" unit="count/min" startDate="2026-11-01 09:00:00 -0600" endDate="2026-11-01 09:00:00 -0600" value="58"/>
 <Record type="HKQuantityTypeIdentifierHeartRateVariabilitySDNN" sourceName="Apple Watch" unit="ms" startDate="2026-11-01 03:00:00 -0600" endDate="2026-11-01 03:00:00 -0600" value="50"/>
 <Record type="HKQuantityTypeIdentifierHeartRateVariabilitySDNN" sourceName="Apple Watch" unit="ms" startDate="2026-11-01 05:00:00 -0600" endDate="2026-11-01 05:00:00 -0600" value="60"/>
 <Record type="HKQuantityTypeIdentifierBodyMass" sourceName="Scale" unit="lb" startDate="2026-11-01 07:10:00 -0600" endDate="2026-11-01 07:10:00 -0600" value="180"/>
 <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="27.5" durationUnit="min" totalDistance="3.1" totalDistanceUnit="mi" totalEnergyBurned="320" sourceName="Apple Watch" startDate="2026-11-01 07:15:00 -0600" endDate="2026-11-01 07:42:30 -0600"/>
 <Workout workoutActivityType="HKWorkoutActivityTypeRunning" duration="30" durationUnit="min" sourceName="Apple Watch" startDate="2026-11-03 07:00:00 -0600" endDate="2026-11-03 07:30:00 -0600">
  <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceWalkingRunning" startDate="2026-11-03 07:00:00 -0600" endDate="2026-11-03 07:30:00 -0600" sum="5" unit="km"/>
  <WorkoutStatistics type="HKQuantityTypeIdentifierActiveEnergyBurned" sum="350" unit="Cal"/>
  <WorkoutStatistics type="HKQuantityTypeIdentifierHeartRate" average="151" minimum="110" maximum="172" unit="count/min"/>
 </Workout>
 <Workout workoutActivityType="HKWorkoutActivityTypeTraditionalStrengthTraining" duration="45" durationUnit="min" sourceName="Apple Watch" startDate="2026-11-02 17:00:00 -0600" endDate="2026-11-02 17:45:00 -0600"/>
</HealthData>
"""


@pytest.fixture
def apple_zip(tmp_path):
    path = tmp_path / "export.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("apple_health_export/export.xml", APPLE_XML)
    return path


def test_apple_health_export(store, apple_zip):
    result = connectors.import_file(store, "apple_health", apple_zip)
    assert result.workouts == 3

    # Phone (6000) and watch (9500) both counted the day: keep one source, not the sum.
    assert store.daily("steps") == {"2026-11-01": 9500}
    # Asleep stages only (3.5h + 4h); awake and in-bed are not sleep. Filed under the wake-up date.
    assert store.daily("sleep_hours") == {"2026-11-01": 7.5}
    assert store.daily("resting_hr") == {"2026-11-01": 58}
    assert store.daily("hrv_ms") == {"2026-11-01": 55}
    assert store.daily("weight_kg")["2026-11-01"] == pytest.approx(81.65, abs=0.01)

    runs = store.workouts(types=["run"])
    assert len(runs) == 2
    old_style, new_style = runs
    assert old_style["distance_m"] == pytest.approx(3.1 * units.M_PER_MILE)
    assert old_style["duration_s"] == 27.5 * 60 and old_style["calories"] == 320
    # iOS 16+ exports carry totals in WorkoutStatistics children
    assert new_style["distance_m"] == 5000 and new_style["calories"] == 350
    assert new_style["avg_hr"] == 151 and new_style["max_hr"] == 172
    assert store.workouts(types=["strength"])[0]["local_date"] == "2026-11-02"


def test_apple_health_import_is_idempotent(store, apple_zip):
    connectors.import_file(store, "apple_health", apple_zip)
    connectors.import_file(store, "apple_health", apple_zip)
    assert len(store.workouts(dedupe=False)) == 3
    assert store.overview()["sources"]["apple_health"]["daily_metrics"]["rows"] == 5


def test_apple_health_rejects_wrong_zip(store, tmp_path):
    bad = tmp_path / "other.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("readme.txt", "nope")
    with pytest.raises(ConnectorError):
        connectors.import_file(store, "apple_health", bad)


@pytest.fixture
def samsung_dir(tmp_path):
    folder = tmp_path / "samsunghealth_me_20261130"
    folder.mkdir()
    (folder / "com.samsung.shealth.exercise.20261130080000.csv").write_text(
        "com.samsung.shealth.exercise,6312001,5\n"
        "com.samsung.health.exercise.start_time,com.samsung.health.exercise.end_time,"
        "com.samsung.health.exercise.duration,com.samsung.health.exercise.distance,"
        "com.samsung.health.exercise.exercise_type,com.samsung.health.exercise.calorie,"
        "com.samsung.health.exercise.mean_heart_rate,com.samsung.health.exercise.max_heart_rate,"
        "com.samsung.health.exercise.time_offset,com.samsung.health.exercise.datauuid,\n"
        "2026-11-02 12:30:00.000,2026-11-02 13:00:00.000,1800000,5000.0,1002,330.5,150,171,UTC-0600,abc-1,\n"
        "2026-11-03 02:00:00.000,2026-11-03 02:40:00.000,2400000,,99999,200,,,UTC-0600,abc-2,\n"
    )
    (folder / "com.samsung.shealth.exercise.weather.20261130080000.csv").write_text("x,1,1\na,b,c,d\n1,2,3,4\n")
    (folder / "com.samsung.shealth.tracker.pedometer_day_summary.20261130080000.csv").write_text(
        "com.samsung.shealth.tracker.pedometer_day_summary,6312001,5\n"
        "step_count,day_time,distance,calorie,deviceuuid,\n"
        "8000,1793577600000,6100,300,phone,\n"
        "10250,1793577600000,7800,380,combined,\n"
    )
    (folder / "com.samsung.shealth.sleep.20261130080000.csv").write_text(
        "com.samsung.shealth.sleep,6312001,5\n"
        "com.samsung.health.sleep.start_time,com.samsung.health.sleep.end_time,sleep_score,"
        "com.samsung.health.sleep.time_offset,\n"
        "2026-11-02 05:00:00.000,2026-11-02 12:00:00.000,82,UTC-0600,\n"
    )
    (folder / "com.samsung.shealth.stress.20261130080000.csv").write_text(
        "com.samsung.shealth.stress,6312001,5\n"
        "start_time,score,time_offset,\n"
        "2026-11-02 15:00:00.000,30,UTC-0600,\n"
        "2026-11-02 21:00:00.000,50,UTC-0600,\n"
    )
    return folder


def test_samsung_health_export(store, samsung_dir):
    result = connectors.import_file(store, "samsung_health", samsung_dir)
    assert result.workouts == 2
    assert any("exercise.2026" in note for note in result.notes)
    assert not any("weather" in note for note in result.notes)   # sibling files are ignored

    run = store.workouts(types=["run"])[0]
    # 12:30 UTC with a -06:00 offset is 06:30 local on the same day
    assert run["local_date"] == "2026-11-02" and run["start_time"].startswith("2026-11-02T06:30:00")
    assert run["duration_s"] == 1800 and run["distance_m"] == 5000 and run["avg_hr"] == 150
    # 02:00 UTC is the evening before, local time; unknown type codes are kept, not guessed
    other = store.workouts(types=["other"])[0]
    assert other["local_date"] == "2026-11-02" and other["extra"]["samsung_exercise_type"] == 99999

    assert store.daily("steps") == {"2026-11-02": 10250}       # 1793577600000 ms = 2026-11-02 UTC; max of the rows
    assert store.daily("sleep_hours") == {"2026-11-02": 7.0}
    assert store.daily("sleep_score") == {"2026-11-02": 82}
    assert store.daily("stress") == {"2026-11-02": 40}


def test_samsung_health_reports_when_nothing_matches(store, tmp_path):
    (tmp_path / "empty").mkdir()
    result = connectors.import_file(store, "samsung_health", tmp_path / "empty")
    assert result.workouts == 0 and "No Samsung Health CSV files recognised" in result.notes[0]


def test_sugarwod_export(store, tmp_path):
    path = tmp_path / "workouts.csv"
    path.write_text(
        "date,title,description,best_result_raw,best_result_display,score_type,barbell_lift,set_details,notes,rx_or_scaled,pr\n"
        '11/02/2026,Back Squat 5x5,"5 sets of 5",225,225,Load,Back Squat,'
        '"[{""success"":true,""load"":205,""reps"":5},{""success"":true,""load"":225,""reps"":5},{""success"":false,""load"":245,""reps"":5}]",felt good,RX,PR\n'
        "11/04/2026,Deadlift 1RM,Find a heavy single,365,365,Load,Deadlift,,,RX,\n"
        "11/05/2026,Bench Press,Work up,185,185,Load,Bench Press,,,RX,\n"
        "11/06/2026,Fran,21-15-9 thrusters and pull-ups,412,6:52,Time,,,,RX,PR\n"
    )
    result = connectors.import_file(store, "sugarwod", path)
    assert result.strength_sets == 4 and result.benchmarks == 1

    squat = store.sets(exercise="Back Squat")
    assert [(round(units.from_kg(s["weight_kg"], "imperial")), s["reps"]) for s in squat] == [(205, 5), (225, 5)]  # failed set dropped
    assert all(s["is_pr"] for s in squat)
    assert store.sets(exercise="Deadlift")[0]["reps"] == 1                # read from "1RM" in the title
    assert store.sets(exercise="Bench Press")[0]["reps"] is None          # not stated: left unknown, never assumed
    fran = store.benchmarks()[0]
    assert fran["name"] == "Fran" and fran["result_text"] == "6:52" and fran["local_date"] == "2026-11-06"


def test_sugarwod_in_kilograms(store, tmp_path):
    path = tmp_path / "workouts.csv"
    path.write_text(
        "date,title,description,best_result_raw,best_result_display,score_type,barbell_lift,set_details,notes,rx_or_scaled,pr\n"
        "11/04/2026,Deadlift 1RM,,150,150,Load,Deadlift,,,RX,\n"
    )
    connectors.import_file(store, "sugarwod", path, unit="kg")
    assert store.sets(exercise="Deadlift")[0]["weight_kg"] == 150


def test_btwb_export(store, tmp_path):
    path = tmp_path / "btwb.csv"
    path.write_text(
        "Date,Workout,Result,Prescribed,Pukie,Work Performed,Notes,Description\n"
        "2026-11-06,Fran,6:52,true,false,12345,,21-15-9\n"
    )
    result = connectors.import_file(store, "btwb", path)
    assert result.benchmarks == 1 and store.benchmarks()[0]["rx"] == "RX"


def test_strength_csv_autodetects_strong_and_hevy_columns(store, tmp_path):
    strong = tmp_path / "strong.csv"
    strong.write_text(
        "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,Notes\n"
        "2026-11-02 17:30:00,Evening,45m,Bench Press (Barbell),1,185,5,0,0,\n"
        "2026-11-02 17:30:00,Evening,45m,Bench Press (Barbell),2,195,3,0,0,\n"
    )
    assert connectors.import_file(store, "strength_csv", strong).strength_sets == 2
    assert [s["reps"] for s in store.sets(exercise="Bench Press")] == [5, 3]

    hevy = tmp_path / "hevy.csv"
    hevy.write_text(
        "title,start_time,end_time,exercise_title,set_index,set_type,weight_kg,reps\n"
        '"Legs","3 Nov 2026, 17:00","3 Nov 2026, 18:00",Squat,0,normal,100,5\n'
    )
    result = connectors.import_file(store, "strength_csv", hevy)
    assert "kg" in result.notes[0]
    squat = store.sets(exercise="Back Squat")[0]
    assert squat["weight_kg"] == 100 and squat["local_date"] == "2026-11-03"


def test_strength_csv_mapping_and_helpful_error(store, tmp_path):
    path = tmp_path / "log.csv"
    path.write_text("When,Movement,Load (kg),Count\n2026-11-02,Deadlift,140,3\n")
    with pytest.raises(ConnectorError) as error:
        connectors.import_file(store, "strength_csv", path)
    assert "Movement" in str(error.value)      # the message lists the columns it found
    mapping = {"date": "When", "exercise": "Movement", "weight": "Load (kg)", "reps": "Count"}
    assert connectors.import_file(store, "strength_csv", path, mapping=mapping).strength_sets == 1
    assert store.sets(exercise="Deadlift")[0]["weight_kg"] == 140


def test_runs_and_daily_csv(store, tmp_path):
    runs = tmp_path / "runs.csv"
    runs.write_text("Date,Distance (mi),Time\n2026-11-02,3.1,27:54\n2026-11-04,1.0,8:05\n")
    assert connectors.import_file(store, "runs_csv", runs).workouts == 2
    first = store.workouts(types=["run"])[0]
    assert first["duration_s"] == 27 * 60 + 54 and first["distance_m"] == pytest.approx(3.1 * units.M_PER_MILE)

    daily = tmp_path / "daily.csv"
    daily.write_text("Date,Step count,Sleep hours,Resting heart rate,Weight (lbs)\n2026-11-02,9100,7.25,57,180\n")
    assert connectors.import_file(store, "daily_csv", daily).daily_metrics == 4
    assert store.daily("steps") == {"2026-11-02": 9100}
    assert store.daily("weight_kg")["2026-11-02"] == pytest.approx(81.65, abs=0.01)


def test_unknown_and_retired_sources_explain_themselves(store):
    with pytest.raises(ConnectorError) as error:
        connectors.sync(store, "fitbit")
    assert "google_health" in str(error.value)
    with pytest.raises(ConnectorError):
        connectors.import_file(store, "nope", "/tmp/x")


def test_csv_rows_with_extra_or_missing_cells_import(store, tmp_path):
    path = tmp_path / "ragged.csv"
    path.write_text("date,exercise,weight,reps\n2026-01-05,Back Squat,225,5,\n2026-01-06,Deadlift,315\n")
    result = connectors.import_file(store, "strength_csv", path)
    assert result.strength_sets == 2
    reps = {s["exercise"]: s["reps"] for s in store.sets()}
    assert reps == {"Back Squat": 5, "Deadlift": None}
