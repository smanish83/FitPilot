"""Samsung Health: reads the personal-data export.

Samsung Health has no cloud API. On the phone its data is reachable through
Health Connect or the Samsung Health Data SDK, both of which need an Android
app. Without one, the route is Samsung Health > Settings > Download personal
data, which writes a folder of CSV files.

Those CSVs are not formally documented and their columns have changed between
app versions, so columns are matched by suffix (".start_time", ".distance")
rather than by exact name, and the result lists which files were recognised.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from ..store import Store
from .base import ConnectorError, ImportResult

SOURCE = "samsung_health"
INFO = {
    "kind": "file",
    "label": "Samsung Health",
    "setup": "In Samsung Health: Settings > Download personal data. Copy the exported folder "
    "(or a zip of it) to this computer, then import_file(source='samsung_health', path=...).",
}

_FILES = {
    "exercise": re.compile(r"com\.samsung\.shealth\.exercise\.\d+\.csv$"),
    "sleep": re.compile(r"com\.samsung\.shealth\.sleep\.\d+\.csv$"),
    "steps": re.compile(r"com\.samsung\.shealth\.tracker\.pedometer_day_summary\.\d+\.csv$"),
    "stress": re.compile(r"com\.samsung\.shealth\.stress\.\d+\.csv$"),
    "weight": re.compile(r"com\.samsung\.health\.weight\.\d+\.csv$"),
}

# Samsung exercise type codes. Only the well-established ones are mapped; any
# other code is stored as "other" with the raw code kept in `extra`, so the
# table can be extended from a real export without re-importing guesses.
_EXERCISE_TYPES = {1001: "walk", 1002: "run", 11007: "cycle", 13001: "hike", 14001: "swim"}


def _texts(path: Path) -> Iterator[tuple[str, str]]:
    """Yield (file name, text) for every CSV in a folder or a zip."""
    if path.is_dir():
        for file in sorted(path.rglob("*.csv")):
            yield file.name, file.read_text(encoding="utf-8-sig", errors="replace")
    elif path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as archive:
            for name in sorted(archive.namelist()):
                if name.lower().endswith(".csv"):
                    yield Path(name).name, archive.read(name).decode("utf-8-sig", errors="replace")
    else:
        raise ConnectorError("Give the exported Samsung Health folder, or a zip of it.")


def _rows(text: str) -> list[dict[str, str]]:
    lines = text.splitlines()
    # The first line is a short metadata line (name, id, version), not the header.
    if lines and len(lines[0].split(",")) < 4 and len(lines) > 1:
        lines = lines[1:]
    reader = csv.reader(io.StringIO("\n".join(lines)))
    try:
        header = next(reader)
    except StopIteration:
        return []
    return [dict(zip(header, row)) for row in reader if row]


def _get(row: dict[str, str], *suffixes: str) -> str | None:
    for suffix in suffixes:
        for key, value in row.items():
            if key and (key == suffix or key.endswith("." + suffix)) and value not in (None, ""):
                return value
    return None


def _num(row: dict[str, str], *suffixes: str) -> float | None:
    value = _get(row, *suffixes)
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _local(row: dict[str, str], field: str) -> datetime | None:
    """Timestamps are UTC with the device offset in a separate 'UTC-0600' column."""
    raw = _get(row, field)
    if not raw:
        return None
    try:
        if raw.isdigit():
            utc = datetime.fromtimestamp(int(raw) / 1000, tz=timezone.utc)
        else:
            utc = datetime.fromisoformat(raw.replace(" ", "T")).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    offset = timedelta()
    match = re.match(r"UTC([+-])(\d{2})(\d{2})", _get(row, "time_offset") or "")
    if match:
        sign = 1 if match.group(1) == "+" else -1
        offset = sign * timedelta(hours=int(match.group(2)), minutes=int(match.group(3)))
    return utc.astimezone(timezone(offset))


def import_path(store: Store, path: str | Path) -> ImportResult:
    root = Path(path).expanduser()
    if not root.exists():
        raise ConnectorError(f"Not found: {root}")
    result = ImportResult(SOURCE)
    workouts: list[dict[str, Any]] = []
    daily: list[tuple[str, str, str, float]] = []
    seen: list[str] = []

    for name, text in _texts(root):
        kind = next((k for k, pattern in _FILES.items() if pattern.search(name)), None)
        if not kind:
            continue
        seen.append(name)
        rows = _rows(text)
        if kind == "exercise":
            workouts += [w for w in map(_exercise, rows) if w]
        elif kind == "steps":
            best: dict[str, float] = {}
            for row in rows:
                day = _local(row, "day_time")
                count = _num(row, "step_count")
                if day and count is not None:
                    key = day.astimezone(timezone.utc).date().isoformat()
                    best[key] = max(best.get(key, 0), count)  # several devices report the same day
            daily += [(d, "steps", SOURCE, v) for d, v in best.items()]
        elif kind == "sleep":
            hours: dict[str, float] = defaultdict(float)
            scores: dict[str, float] = {}
            for row in rows:
                start, end = _local(row, "start_time"), _local(row, "end_time")
                if not (start and end):
                    continue
                day = end.date().isoformat()
                minutes = _num(row, "sleep_duration")
                hours[day] += (minutes / 60.0) if minutes else (end - start).total_seconds() / 3600.0
                score = _num(row, "sleep_score")
                if score:
                    scores[day] = max(scores.get(day, 0), score)
            daily += [(d, "sleep_hours", SOURCE, round(h, 2)) for d, h in hours.items() if 0.5 <= h <= 16]
            daily += [(d, "sleep_score", SOURCE, s) for d, s in scores.items()]
        elif kind == "stress":
            by_day: dict[str, list[float]] = defaultdict(list)
            for row in rows:
                when, score = _local(row, "start_time"), _num(row, "score")
                if when and score is not None:
                    by_day[when.date().isoformat()].append(score)
            daily += [(d, "stress", SOURCE, round(sum(v) / len(v), 1)) for d, v in by_day.items()]
        elif kind == "weight":
            for row in rows:
                when, kg = _local(row, "start_time"), _num(row, "weight")
                if when and kg:
                    daily.append((when.date().isoformat(), "weight_kg", SOURCE, round(kg, 2)))

    result.workouts = store.add_workouts(workouts)
    result.daily_metrics = store.add_daily(daily)
    if seen:
        result.notes.append("Files read: " + ", ".join(seen))
    else:
        result.notes.append(
            "No Samsung Health CSV files recognised (expected names like "
            "com.samsung.shealth.exercise.<timestamp>.csv)."
        )
    return result


def _exercise(row: dict[str, str]) -> dict[str, Any] | None:
    start = _local(row, "start_time")
    if not start:
        return None
    code = int(_num(row, "exercise_type") or 0)
    duration_ms = _num(row, "duration")
    return {
        "id": f"{SOURCE}:{_get(row, 'datauuid') or start.isoformat()}",
        "source": SOURCE,
        "activity_type": _EXERCISE_TYPES.get(code, "other"),
        "start_time": start.isoformat(),
        "local_date": start.date().isoformat(),
        "duration_s": duration_ms / 1000.0 if duration_ms else None,
        "distance_m": _num(row, "distance"),
        "calories": _num(row, "calorie"),
        "avg_hr": _num(row, "mean_heart_rate"),
        "max_hr": _num(row, "max_heart_rate"),
        "name": _get(row, "exercise_custom_type", "title"),
        "extra": {"samsung_exercise_type": code},
    }
