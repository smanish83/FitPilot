"""CSV importers: CrossFit apps and anything else that can export a spreadsheet.

  sugarwod      SugarWOD "Export Workouts" file (workouts.csv)
  btwb          Beyond the Whiteboard results export
  strength_csv  any set log: Strong, Hevy, a spreadsheet (date, exercise, weight, reps)
  runs_csv      any run log (date, distance, duration)
  daily_csv     any daily table (date + steps / sleep / resting HR / HRV / stress / weight)

Column names are matched case-insensitively against alias lists, and a
`mapping` argument overrides them, so most apps' exports work without editing.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from dateutil import parser as dateparser

from .. import config, units
from ..analytics.strength import canonical_exercise
from ..store import Store
from .base import ConnectorError, ImportResult

INFO = {
    "sugarwod": {
        "kind": "file", "label": "SugarWOD (CrossFit)",
        "setup": "In SugarWOD: profile > Export Workouts (the CSV is emailed to you). "
        "Then import_file(source='sugarwod', path=...).",
    },
    "btwb": {
        "kind": "file", "label": "Beyond the Whiteboard (CrossFit)",
        "setup": "In btwb: Calendar view > export results to CSV. Then import_file(source='btwb', path=...).",
    },
    "strength_csv": {
        "kind": "file", "label": "Any strength log (Strong, Hevy, Wodify export, spreadsheet)",
        "setup": "CSV with date, exercise, weight and reps columns. import_file(source='strength_csv', path=...).",
    },
    "runs_csv": {
        "kind": "file", "label": "Any run log",
        "setup": "CSV with date, distance and duration columns. import_file(source='runs_csv', path=...).",
    },
    "daily_csv": {
        "kind": "file", "label": "Any daily metrics table",
        "setup": "CSV with a date column plus steps / sleep_hours / resting_hr / hrv_ms / stress / weight.",
    },
}

_ALIASES = {
    "date": ("date", "start_time", "start time", "day", "workout date", "start_date"),
    "exercise": ("exercise name", "exercise_title", "exercise", "lift", "movement", "barbell_lift", "name"),
    "weight": ("weight", "weight_lbs", "weight_kg", "weight (lbs)", "weight (kg)", "load", "weight_lb"),
    "reps": ("reps", "repetitions", "rep"),
    "set_index": ("set order", "set_index", "set", "set number"),
    "distance": ("distance", "distance_miles", "distance (mi)", "distance (km)", "distance_km", "distance_m", "miles", "km"),
    "duration": ("duration", "time", "moving_time", "duration_seconds", "elapsed time", "seconds"),
    "steps": ("steps", "step count", "step_count"),
    "sleep_hours": ("sleep_hours", "sleep hours", "hours asleep", "sleep"),
    "resting_hr": ("resting_hr", "resting heart rate", "rhr", "resting heart rate (bpm)"),
    "hrv_ms": ("hrv_ms", "hrv", "heart rate variability"),
    "stress": ("stress", "stress score"),
    "weight_body": ("body weight", "bodyweight", "weight_body", "body_weight", "weight", "weight_kg", "weight_lbs", "weight (lbs)", "weight (kg)"),
}


def _read(path: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    file = Path(path).expanduser()
    if not file.exists():
        raise ConnectorError(f"File not found: {file}")
    with open(file, newline="", encoding="utf-8-sig", errors="replace") as handle:
        sample = handle.read(4096)
        handle.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(handle, dialect=dialect)
        # DictReader files surplus cells (a trailing comma, say) under the key None
        # as a list, and fills missing cells with None; drop the one, blank the other.
        rows = [
            {k.strip(): (v or "").strip() for k, v in row.items() if k is not None and not isinstance(v, list)}
            for row in reader
        ]
        return [h.strip() for h in (reader.fieldnames or [])], rows


def _columns(header: list[str], wanted: tuple[str, ...], mapping: dict[str, str] | None) -> dict[str, str]:
    lower = {h.lower(): h for h in header}
    found: dict[str, str] = {}
    for field in wanted:
        if mapping and mapping.get(field):
            if mapping[field] not in header:
                raise ConnectorError(f"mapping['{field}'] = '{mapping[field]}' is not a column. Columns: {header}")
            found[field] = mapping[field]
            continue
        for alias in _ALIASES[field]:
            if alias in lower:
                found[field] = lower[alias]
                break
    return found


def _date(value: str) -> str | None:
    if not value:
        return None
    try:
        return dateparser.parse(value).date().isoformat()
    except (ValueError, OverflowError):
        return None


def _float(value: str | None) -> float | None:
    if not value:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
    return float(match.group()) if match else None


def _seconds(value: str | None, column: str = "") -> float | None:
    """'25:30', '1:02:05', '1530', '25.5 min' -> seconds."""
    if not value:
        return None
    if ":" in value:
        try:
            parts = [float(p) for p in value.split(":")]
        except ValueError:
            return None
        return sum(p * 60 ** i for i, p in enumerate(reversed(parts)))
    number = _float(value)
    if number is None:
        return None
    low = (value + " " + column).lower()
    if "min" in low:
        return number * 60
    return number


def _unit_from(column: str, default: str) -> str:
    low = column.lower()
    for token, unit in (("lb", "lb"), ("kg", "kg"), ("mile", "mi"), ("(mi", "mi"), ("km", "km"), ("_m", "m")):
        if token in low:
            return unit
    return default


def _key(*parts: Any) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:16]


# ------------------------------------------------------------------ SugarWOD
def import_sugarwod(store: Store, path: str | Path, unit: str | None = None) -> ImportResult:
    """Barbell lifts become strength sets; everything else becomes a benchmark."""
    source = "sugarwod"
    unit = unit or units.weight_unit(config.units())
    header, rows = _read(path)
    if "title" not in [h.lower() for h in header]:
        raise ConnectorError(f"This does not look like a SugarWOD export. Columns found: {header}")
    result = ImportResult(source)
    sets: list[dict[str, Any]] = []
    benchmarks: list[dict[str, Any]] = []
    unknown_reps = 0
    for n, raw in enumerate(rows):
        row = {k.lower(): v for k, v in raw.items()}
        day = _date(row.get("date", ""))
        if not day:
            continue
        lift = row.get("barbell_lift", "")
        is_pr = row.get("pr", "").upper() in {"PR", "TRUE", "YES", "1"}
        if lift:
            parsed = _sugarwod_sets(row)
            if not parsed:
                unknown_reps += 1
            for i, (load, reps) in enumerate(parsed):
                sets.append({
                    "source": source, "local_date": day, "exercise": canonical_exercise(lift),
                    "raw_exercise": lift, "weight_kg": units.to_kg(load, unit), "reps": reps,
                    "set_index": i, "is_pr": is_pr,
                })
        else:
            benchmarks.append({
                "id": f"{source}:{_key(day, row.get('title'), n)}", "source": source, "local_date": day,
                "name": row.get("title") or "Workout", "result_text": row.get("best_result_display"),
                "result_value": _float(row.get("best_result_raw")), "score_type": row.get("score_type"),
                "rx": row.get("rx_or_scaled"), "is_pr": is_pr,
            })
    result.strength_sets = store.add_sets(sets)
    result.benchmarks = store.add_benchmarks(benchmarks)
    if unknown_reps:
        result.notes.append(f"{unknown_reps} barbell rows had no readable load and were skipped.")
    result.notes.append(f"Loads read as {unit}. Pass unit='kg' if your gym logs in kilograms.")
    return result


def _sugarwod_sets(row: dict[str, str]) -> list[tuple[float, int | None]]:
    """Read per-set detail when present, otherwise fall back to the best result.
    Reps stay None when the file does not say; such sets count toward 'heaviest
    lifted' but are never used to estimate a 1RM."""
    details = row.get("set_details", "")
    if details:
        try:
            data = json.loads(details)
        except ValueError:
            data = None
        if isinstance(data, list):
            out = []
            for item in data:
                if not isinstance(item, dict):
                    continue
                load = item.get("load", item.get("weight"))
                reps = item.get("reps")
                if item.get("success") is False or load in (None, ""):
                    continue
                try:
                    out.append((float(load), int(reps) if reps not in (None, "") else None))
                except (TypeError, ValueError):
                    continue
            if out:
                return out
    load = _float(row.get("best_result_raw"))
    if not load:
        return []
    text = f"{row.get('title', '')} {row.get('description', '')}"
    match = re.search(r"\b(\d{1,2})\s*-?\s*(?:rm|rep max)\b", text, flags=re.I)
    return [(load, int(match.group(1)) if match else None)]


# ---------------------------------------------------------------------- btwb
def import_btwb(store: Store, path: str | Path) -> ImportResult:
    source = "btwb"
    header, rows = _read(path)
    lower = [h.lower() for h in header]
    if "workout" not in lower or "result" not in lower:
        raise ConnectorError(f"This does not look like a btwb export. Columns found: {header}")
    result = ImportResult(source)
    benchmarks = []
    for n, raw in enumerate(rows):
        row = {k.lower(): v for k, v in raw.items()}
        day = _date(row.get("date", ""))
        if not day:
            continue
        benchmarks.append({
            "id": f"{source}:{_key(day, row.get('workout'), n)}", "source": source, "local_date": day,
            "name": row.get("workout") or "Workout", "result_text": row.get("result"),
            "result_value": _float(row.get("result")), "score_type": None,
            "rx": "RX" if row.get("prescribed", "").lower() == "true" else "SCALED",
        })
    result.benchmarks = store.add_benchmarks(benchmarks)
    result.notes.append("btwb results are free text, so they are stored as benchmarks, not as weight x reps sets.")
    return result


# ------------------------------------------------------------ generic tables
def import_strength_csv(
    store: Store, path: str | Path, unit: str | None = None,
    mapping: dict[str, str] | None = None, source: str = "strength_csv",
) -> ImportResult:
    header, rows = _read(path)
    cols = _columns(header, ("date", "exercise", "weight", "reps", "set_index"), mapping)
    missing = [f for f in ("date", "exercise", "weight") if f not in cols]
    if missing:
        raise ConnectorError(f"Could not find column(s) {missing}. Columns found: {header}. Pass a mapping.")
    unit = unit or _unit_from(cols["weight"], units.weight_unit(config.units()))
    sets = []
    for n, row in enumerate(rows):
        day, load = _date(row[cols["date"]]), _float(row[cols["weight"]])
        name = row[cols["exercise"]]
        if not (day and load and name):
            continue
        reps = _float(row[cols["reps"]]) if "reps" in cols else None
        index = _float(row[cols["set_index"]]) if "set_index" in cols else None
        sets.append({
            "source": source, "local_date": day, "exercise": canonical_exercise(name),
            "raw_exercise": name, "weight_kg": units.to_kg(load, unit),
            "reps": int(reps) if reps else None, "set_index": int(index) if index is not None else n,
        })
    result = ImportResult(source, strength_sets=store.add_sets(sets))
    result.notes.append(f"Weights read as {unit}.")
    return result


def import_runs_csv(
    store: Store, path: str | Path, unit: str | None = None,
    mapping: dict[str, str] | None = None, source: str = "runs_csv",
) -> ImportResult:
    header, rows = _read(path)
    cols = _columns(header, ("date", "distance", "duration"), mapping)
    missing = [f for f in ("date", "distance", "duration") if f not in cols]
    if missing:
        raise ConnectorError(f"Could not find column(s) {missing}. Columns found: {header}. Pass a mapping.")
    unit = unit or _unit_from(cols["distance"], units.distance_unit(config.units()))
    workouts = []
    for n, row in enumerate(rows):
        day = _date(row[cols["date"]])
        distance = _float(row[cols["distance"]])
        duration = _seconds(row[cols["duration"]], cols["duration"])
        if not (day and distance and duration):
            continue
        workouts.append({
            "id": f"{source}:{_key(day, distance, duration, n)}", "source": source, "activity_type": "run",
            "start_time": f"{day}T12:00:00", "local_date": day, "duration_s": duration,
            "distance_m": units.to_metres(distance, unit), "name": "Run",
        })
    result = ImportResult(source, workouts=store.add_workouts(workouts))
    result.notes.append(f"Distances read as {unit}.")
    return result


def import_daily_csv(
    store: Store, path: str | Path, mapping: dict[str, str] | None = None, source: str = "daily_csv",
) -> ImportResult:
    header, rows = _read(path)
    metrics = ("steps", "sleep_hours", "resting_hr", "hrv_ms", "stress", "weight_body")
    cols = _columns(header, ("date",) + metrics, mapping)
    if "date" not in cols or len(cols) < 2:
        raise ConnectorError(f"Need a date column and at least one metric. Columns found: {header}.")
    daily = []
    for row in rows:
        day = _date(row[cols["date"]])
        if not day:
            continue
        for metric in metrics:
            if metric not in cols:
                continue
            value = _float(row[cols[metric]])
            if value is None:
                continue
            if metric == "weight_body":
                unit = _unit_from(cols[metric], units.weight_unit(config.units()))
                daily.append((day, "weight_kg", source, round(units.to_kg(value, unit), 2)))
            else:
                daily.append((day, metric, source, value))
    return ImportResult(source, daily_metrics=store.add_daily(daily))
