"""SQLite store. One normalised schema that every connector writes into.

Tables
  workouts       one row per activity (run, strength session, class ...)
  strength_sets  one row per lifted set (weight in kg, reps may be unknown)
  daily_metrics  one value per (date, metric, source): steps, sleep_hours, hrv_ms ...
  benchmarks     named results that are not plain weight x reps (CrossFit WODs etc.)
  sync_state     small key/value table for connectors (last sync time ...)

Writes are upserts keyed on a stable id, so importing the same export twice is safe.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS workouts (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    activity_type TEXT NOT NULL,
    start_time TEXT NOT NULL,
    local_date TEXT NOT NULL,
    duration_s REAL,
    distance_m REAL,
    calories REAL,
    avg_hr REAL,
    max_hr REAL,
    name TEXT,
    extra TEXT
);
CREATE INDEX IF NOT EXISTS idx_workouts_date ON workouts(local_date);

CREATE TABLE IF NOT EXISTS strength_sets (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    local_date TEXT NOT NULL,
    exercise TEXT NOT NULL,
    raw_exercise TEXT,
    weight_kg REAL NOT NULL,
    reps INTEGER,
    set_index INTEGER,
    is_pr INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sets_ex ON strength_sets(exercise, local_date);

CREATE TABLE IF NOT EXISTS daily_metrics (
    local_date TEXT NOT NULL,
    metric TEXT NOT NULL,
    source TEXT NOT NULL,
    value REAL NOT NULL,
    PRIMARY KEY (local_date, metric, source)
);

CREATE TABLE IF NOT EXISTS benchmarks (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    local_date TEXT NOT NULL,
    name TEXT NOT NULL,
    result_text TEXT,
    result_value REAL,
    score_type TEXT,
    rx TEXT,
    is_pr INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sync_state (
    source TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT,
    PRIMARY KEY (source, key)
);
"""

DAILY_METRICS = {
    "steps": "Steps per day",
    "sleep_hours": "Hours asleep (night ending on this date)",
    "sleep_score": "Sleep score reported by the source (0-100)",
    "resting_hr": "Resting heart rate (bpm)",
    "hrv_ms": "Heart rate variability (ms)",
    "stress": "Stress score reported by the source (0-100)",
    "weight_kg": "Body weight (kg)",
    "active_minutes": "Active minutes",
    "splat_points": "Orangetheory splat points",
}


def _iso(d: str | date | None) -> str | None:
    if d is None:
        return None
    return d.isoformat() if isinstance(d, date) else str(d)[:10]


def _as_utc(ts: str) -> datetime:
    """Parse a stored start_time; naive values are treated as UTC."""
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        dt = datetime.fromisoformat(ts[:10])
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class Store:
    def __init__(self, path: str | Path | None = None):
        self.path = str(path) if path else str(config.db_path())
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------- writes
    def add_workouts(self, rows: Iterable[dict[str, Any]]) -> int:
        data = [
            (
                r["id"], r["source"], r.get("activity_type") or "other", r["start_time"],
                r["local_date"], r.get("duration_s"), r.get("distance_m"), r.get("calories"),
                r.get("avg_hr"), r.get("max_hr"), r.get("name"),
                json.dumps(r["extra"]) if r.get("extra") else None,
            )
            for r in rows
        ]
        self.conn.executemany(
            "INSERT OR REPLACE INTO workouts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", data
        )
        self.conn.commit()
        return len(data)

    def add_sets(self, rows: Iterable[dict[str, Any]]) -> int:
        data = []
        for r in rows:
            set_id = r.get("id") or ":".join(
                str(x) for x in (
                    r["source"], r["local_date"], r["exercise"], r.get("set_index", 0),
                    round(r["weight_kg"], 2), r.get("reps"),
                )
            )
            data.append(
                (
                    set_id, r["source"], r["local_date"], r["exercise"], r.get("raw_exercise"),
                    r["weight_kg"], r.get("reps"), r.get("set_index"), int(bool(r.get("is_pr"))),
                )
            )
        self.conn.executemany(
            "INSERT OR REPLACE INTO strength_sets VALUES (?,?,?,?,?,?,?,?,?)", data
        )
        self.conn.commit()
        return len(data)

    def add_daily(self, rows: Iterable[tuple[str, str, str, float]]) -> int:
        """rows: (local_date, metric, source, value)"""
        data = [(d, m, s, float(v)) for d, m, s, v in rows if v is not None]
        self.conn.executemany("INSERT OR REPLACE INTO daily_metrics VALUES (?,?,?,?)", data)
        self.conn.commit()
        return len(data)

    def add_benchmarks(self, rows: Iterable[dict[str, Any]]) -> int:
        data = [
            (
                r["id"], r["source"], r["local_date"], r["name"], r.get("result_text"),
                r.get("result_value"), r.get("score_type"), r.get("rx"), int(bool(r.get("is_pr"))),
            )
            for r in rows
        ]
        self.conn.executemany("INSERT OR REPLACE INTO benchmarks VALUES (?,?,?,?,?,?,?,?,?)", data)
        self.conn.commit()
        return len(data)

    def set_state(self, source: str, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO sync_state VALUES (?,?,?)", (source, key, value))
        self.conn.commit()

    def get_state(self, source: str, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM sync_state WHERE source=? AND key=?", (source, key)
        ).fetchone()
        return row["value"] if row else None

    # -------------------------------------------------------------- reads
    def _source_rank(self, metric: str | None = None) -> dict[str, int]:
        """Lower rank wins. Explicit FITPILOT_SOURCE_PRIORITY first, then the
        source with the most rows (the most complete history)."""
        explicit = config.source_priority()
        if metric:
            counts = self.conn.execute(
                "SELECT source, COUNT(*) n FROM daily_metrics WHERE metric=? GROUP BY source",
                (metric,),
            ).fetchall()
        else:
            counts = self.conn.execute(
                "SELECT source, COUNT(*) n FROM workouts GROUP BY source"
            ).fetchall()
        by_count = sorted(counts, key=lambda r: (-r["n"], r["source"]))
        order = explicit + [r["source"] for r in by_count if r["source"] not in explicit]
        return {s: i for i, s in enumerate(order)}

    def workouts(
        self,
        start: str | date | None = None,
        end: str | date | None = None,
        types: Iterable[str] | None = None,
        dedupe: bool = True,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM workouts WHERE 1=1"
        args: list[Any] = []
        if start:
            sql += " AND local_date >= ?"
            args.append(_iso(start))
        if end:
            sql += " AND local_date <= ?"
            args.append(_iso(end))
        if types:
            types = list(types)
            sql += f" AND activity_type IN ({','.join('?' * len(types))})"
            args.extend(types)
        sql += " ORDER BY start_time"
        rows = []
        for r in self.conn.execute(sql, args):
            row = dict(r)
            row["extra"] = json.loads(row["extra"]) if row["extra"] else {}
            rows.append(row)
        rows.sort(key=lambda r: _as_utc(r["start_time"]))
        return self._dedupe_workouts(rows) if dedupe else rows

    def _dedupe_workouts(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The same session often arrives from two sources (a watch run that also
        syncs to Strava). Keep one: same activity type, starts within 10 minutes."""
        rank = self._source_rank()
        kept: list[dict[str, Any]] = []
        recent: dict[str, list[tuple[datetime, int]]] = defaultdict(list)
        for row in rows:
            start = _as_utc(row["start_time"])
            match = None
            for other_start, idx in reversed(recent[row["activity_type"]]):
                gap = abs((start - other_start).total_seconds())
                if gap > 600:
                    break
                if kept[idx]["source"] != row["source"]:
                    match = idx
                    break
            if match is None:
                recent[row["activity_type"]].append((start, len(kept)))
                kept.append(row)
                continue
            current = kept[match]
            better = (
                rank.get(row["source"], 99), row.get("distance_m") is None
            ) < (rank.get(current["source"], 99), current.get("distance_m") is None)
            if better:
                kept[match] = row
        return kept

    def sets(
        self,
        exercise: str | None = None,
        start: str | date | None = None,
        end: str | date | None = None,
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM strength_sets WHERE 1=1"
        args: list[Any] = []
        if exercise:
            sql += " AND exercise = ?"
            args.append(exercise)
        if start:
            sql += " AND local_date >= ?"
            args.append(_iso(start))
        if end:
            sql += " AND local_date <= ?"
            args.append(_iso(end))
        sql += " ORDER BY local_date, set_index"
        return [dict(r) for r in self.conn.execute(sql, args)]

    def daily(
        self, metric: str, start: str | date | None = None, end: str | date | None = None
    ) -> dict[str, float]:
        """One value per date, taken from the preferred source for that metric."""
        rank = self._source_rank(metric)
        sql = "SELECT local_date, source, value FROM daily_metrics WHERE metric=?"
        args: list[Any] = [metric]
        if start:
            sql += " AND local_date >= ?"
            args.append(_iso(start))
        if end:
            sql += " AND local_date <= ?"
            args.append(_iso(end))
        best: dict[str, tuple[int, float]] = {}
        for r in self.conn.execute(sql, args):
            candidate = (rank.get(r["source"], 99), r["value"])
            if r["local_date"] not in best or candidate[0] < best[r["local_date"]][0]:
                best[r["local_date"]] = candidate
        return {d: v for d, (_, v) in sorted(best.items())}

    def benchmarks(
        self, start: str | date | None = None, end: str | date | None = None
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM benchmarks WHERE 1=1"
        args: list[Any] = []
        if start:
            sql += " AND local_date >= ?"
            args.append(_iso(start))
        if end:
            sql += " AND local_date <= ?"
            args.append(_iso(end))
        return [dict(r) for r in self.conn.execute(sql + " ORDER BY local_date", args)]

    def exercises(self) -> list[dict[str, Any]]:
        return [
            dict(r)
            for r in self.conn.execute(
                "SELECT exercise, COUNT(*) sets, MIN(local_date) first, MAX(local_date) last "
                "FROM strength_sets GROUP BY exercise ORDER BY sets DESC"
            )
        ]

    def overview(self) -> dict[str, Any]:
        out: dict[str, Any] = {"database": self.path, "sources": {}}
        for table in ("workouts", "strength_sets", "daily_metrics", "benchmarks"):
            for r in self.conn.execute(
                f"SELECT source, COUNT(*) n, MIN(local_date) first, MAX(local_date) last "
                f"FROM {table} GROUP BY source"
            ):
                out["sources"].setdefault(r["source"], {})[table] = {
                    "rows": r["n"], "first": r["first"], "last": r["last"],
                }
        span = self.conn.execute(
            "SELECT MIN(d) first, MAX(d) last FROM ("
            "SELECT local_date d FROM workouts UNION ALL "
            "SELECT local_date FROM strength_sets UNION ALL "
            "SELECT local_date FROM daily_metrics)"
        ).fetchone()
        out["first_date"], out["last_date"] = span["first"], span["last"]
        return out

    def date_range(self) -> tuple[str | None, str | None]:
        o = self.overview()
        return o["first_date"], o["last_date"]

    def clear_source(self, source: str) -> int:
        total = 0
        for table in ("workouts", "strength_sets", "daily_metrics", "benchmarks", "sync_state"):
            total += self.conn.execute(f"DELETE FROM {table} WHERE source=?", (source,)).rowcount
        self.conn.commit()
        return total
