"""Apple Health: reads the export produced by the Health app.

Apple offers no cloud API and no web portal for Health data; it lives on the
iPhone. The supported route is Health app > profile picture > Export All Health
Data, which produces export.zip containing apple_health_export/export.xml.

The file can be several GB, so it is stream-parsed. The same steps are often
recorded by both the phone and the watch; summing them would double count, so
per day we keep the single source that recorded the most.
"""

from __future__ import annotations

import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import IO, Any
from xml.etree import ElementTree as ET

from .. import units
from ..store import Store
from .base import ConnectorError, ImportResult, classify_activity

SOURCE = "apple_health"
INFO = {
    "kind": "file",
    "label": "Apple Health",
    "setup": "On the iPhone: Health app > profile picture > Export All Health Data. "
    "Then import_file(source='apple_health', path='/path/to/export.zip').",
}

_FMT = "%Y-%m-%d %H:%M:%S %z"
_STEP = "HKQuantityTypeIdentifierStepCount"
_SLEEP = "HKCategoryTypeIdentifierSleepAnalysis"
_RHR = "HKQuantityTypeIdentifierRestingHeartRate"
_HRV = "HKQuantityTypeIdentifierHeartRateVariabilitySDNN"
_MASS = "HKQuantityTypeIdentifierBodyMass"
_DISTANCE_STATS = (
    "HKQuantityTypeIdentifierDistanceWalkingRunning",
    "HKQuantityTypeIdentifierDistanceCycling",
    "HKQuantityTypeIdentifierDistanceSwimming",
)
_ENERGY_STAT = "HKQuantityTypeIdentifierActiveEnergyBurned"
_HR_STAT = "HKQuantityTypeIdentifierHeartRate"

_WORKOUT_TYPES = {
    "Running": "run", "Walking": "walk", "Hiking": "hike", "Cycling": "cycle",
    "Swimming": "swim", "Rowing": "row",
    "TraditionalStrengthTraining": "strength", "FunctionalStrengthTraining": "strength",
    "HighIntensityIntervalTraining": "hiit", "CrossTraining": "crossfit",
    "Yoga": "yoga", "Pilates": "yoga", "MindAndBody": "yoga",
}


def _open_xml(path: Path) -> IO[bytes]:
    if path.is_dir():
        path = path / "export.xml"
    if not path.exists():
        raise ConnectorError(f"File not found: {path}")
    if path.suffix.lower() == ".zip":
        try:
            archive = zipfile.ZipFile(path)
        except zipfile.BadZipFile as error:
            raise ConnectorError(f"Not a readable zip file: {path}") from error
        names = [n for n in archive.namelist() if n.endswith("export.xml")]
        if not names:
            raise ConnectorError("No export.xml inside that zip. Is it an Apple Health export?")
        return archive.open(names[0])
    return open(path, "rb")


def _seconds(start: str, end: str) -> float:
    return (datetime.strptime(end, _FMT) - datetime.strptime(start, _FMT)).total_seconds()


def _duration_s(value: str | None, unit: str | None) -> float | None:
    if not value:
        return None
    factor = {"min": 60.0, "hr": 3600.0, "s": 1.0}.get((unit or "min").lower(), 60.0)
    return float(value) * factor


def _consume(events, steps, asleep, in_bed, samples, weight, workouts) -> None:
    depth = 0
    root = None
    for event, elem in events:
        if event == "start":
            depth += 1
            if root is None:
                root = elem
            continue
        depth -= 1
        if depth != 1:  # only act on direct children of <HealthData>
            continue
        a = elem.attrib
        if elem.tag == "Record":
            kind = a.get("type")
            try:
                if kind == _STEP:
                    steps[a["startDate"][:10]][a.get("sourceName", "")] += float(a["value"])
                elif kind == _SLEEP:
                    value = a.get("value", "")
                    hours = _seconds(a["startDate"], a["endDate"]) / 3600.0
                    day = a["endDate"][:10]  # the morning you woke up
                    if "Asleep" in value:
                        asleep[day][a.get("sourceName", "")] += hours
                    elif value.endswith("InBed"):
                        in_bed[day][a.get("sourceName", "")] += hours
                elif kind == _RHR:
                    samples["resting_hr"][a["startDate"][:10]].append(float(a["value"]))
                elif kind == _HRV:
                    samples["hrv_ms"][a["startDate"][:10]].append(float(a["value"]))
                elif kind == _MASS:
                    day = a["startDate"][:10]
                    if day not in weight or a["startDate"] > weight[day][0]:
                        weight[day] = (a["startDate"], units.to_kg(float(a["value"]), a.get("unit", "kg")))
            except (KeyError, ValueError):
                pass
        elif elem.tag == "Workout":
            row = _workout(elem)
            if row:
                workouts.append(row)
        root.clear()


def import_path(store: Store, path: str | Path) -> ImportResult:
    result = ImportResult(SOURCE)
    steps: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    asleep: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    in_bed: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    samples: dict[str, dict[str, list[float]]] = {"resting_hr": defaultdict(list), "hrv_ms": defaultdict(list)}
    weight: dict[str, tuple[str, float]] = {}
    workouts: list[dict[str, Any]] = []

    with _open_xml(Path(path).expanduser()) as handle:
        try:
            _consume(ET.iterparse(handle, events=("start", "end")), steps, asleep, in_bed, samples, weight, workouts)
        except ET.ParseError as error:
            raise ConnectorError(f"This file is not a valid Apple Health export.xml ({error}).") from error

    daily: list[tuple[str, str, str, float]] = []
    daily += [(d, "steps", SOURCE, round(max(by_src.values()))) for d, by_src in steps.items()]
    for day in set(asleep) | set(in_bed):
        hours = max(asleep[day].values()) if asleep.get(day) else max(in_bed[day].values())
        if 0.5 <= hours <= 16:
            daily.append((day, "sleep_hours", SOURCE, round(hours, 2)))
    for metric, by_day in samples.items():
        daily += [(d, metric, SOURCE, round(sum(v) / len(v), 1)) for d, v in by_day.items()]
    daily += [(d, "weight_kg", SOURCE, round(kg, 2)) for d, (_, kg) in weight.items()]

    result.workouts = store.add_workouts(workouts)
    result.daily_metrics = store.add_daily(daily)
    if not workouts and not daily:
        result.notes.append("Nothing recognised in this export.")
    return result


def _workout(elem: ET.Element) -> dict[str, Any] | None:
    a = elem.attrib
    start = a.get("startDate")
    if not start:
        return None
    label = a.get("workoutActivityType", "").replace("HKWorkoutActivityType", "")
    activity = _WORKOUT_TYPES.get(label) or classify_activity(label)

    duration = _duration_s(a.get("duration"), a.get("durationUnit"))
    if duration is None and a.get("endDate"):
        duration = _seconds(start, a["endDate"])

    distance = None
    if a.get("totalDistance"):
        distance = units.to_metres(float(a["totalDistance"]), a.get("totalDistanceUnit", "km"))
    calories = float(a["totalEnergyBurned"]) if a.get("totalEnergyBurned") else None
    avg_hr = max_hr = None
    # iOS 16+ moved the totals into <WorkoutStatistics> children.
    for stat in elem.iter("WorkoutStatistics"):
        s = stat.attrib
        kind = s.get("type")
        if kind in _DISTANCE_STATS and s.get("sum") and distance is None:
            distance = units.to_metres(float(s["sum"]), s.get("unit", "km"))
        elif kind == _ENERGY_STAT and s.get("sum") and calories is None:
            calories = float(s["sum"])
        elif kind == _HR_STAT:
            avg_hr = float(s["average"]) if s.get("average") else avg_hr
            max_hr = float(s["maximum"]) if s.get("maximum") else max_hr

    iso = datetime.strptime(start, _FMT).isoformat()
    return {
        "id": f"{SOURCE}:{iso}:{label}",
        "source": SOURCE,
        "activity_type": activity,
        "start_time": iso,
        "local_date": start[:10],
        "duration_s": duration,
        "distance_m": distance,
        "calories": calories,
        "avg_hr": avg_hr,
        "max_hr": max_hr,
        "name": label or None,
        "extra": {"recorded_by": a.get("sourceName")} if a.get("sourceName") else None,
    }
