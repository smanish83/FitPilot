"""FitPilot MCP server.

Run with `fitpilot` (stdio). Every tool reads or writes one local SQLite file;
the only network calls are the ones a sync connector makes to its own service.
"""

from __future__ import annotations

import json
from datetime import date as _date
from datetime import datetime
from typing import Any

from mcp.server.mcpserver import Image, MCPServer  # mcp 2.x (FastMCP was renamed to MCPServer)

from . import config, connectors, demo, report, units, visuals
from .analytics import focus, running, strength, summary
from .analytics.strength import canonical_exercise
from .connectors import ConnectorError
from .store import DAILY_METRICS, Store

INSTRUCTIONS = """FitPilot holds the user's health and fitness history from all their apps in one local store.

Typical flow: list_sources to see what is connected -> import_file / sync_source to bring data in ->
then get_summary, mile_time_progress, current_max, estimate_max, focus_recommendations, recovery_impact,
generate_report. Periods are daily, weekly, monthly or yearly. Dates are YYYY-MM-DD.

Report numbers exactly as returned. Estimated 1RM is a formula prediction, not a tested lift; recovery findings
are correlations in the user's own data, not causes; focus areas are general fitness guidance, not medical advice."""

mcp = MCPServer("FitPilot", instructions=INSTRUCTIONS)


def _run(fn, *args: Any, **kwargs: Any) -> dict[str, Any]:
    store = Store()
    try:
        return fn(store, *args, **kwargs)
    except (ConnectorError, ValueError, OSError) as error:
        return {"error": str(error)}
    finally:
        store.close()


def _with_chart(name: str, png: bytes | None, data: dict[str, Any]) -> list[Any]:
    """Return the numbers as JSON text plus the chart as an image; the PNG is
    also saved so it can be opened or attached."""
    if not png:
        return [json.dumps(data, indent=2)]
    path = config.output_dir("charts") / f"{name}_{datetime.now():%Y%m%d_%H%M%S}.png"
    path.write_bytes(png)
    data = {**data, "chart_file": str(path)}
    return [json.dumps(data, indent=2), Image(data=png, format="png")]


def _day(value: str | None) -> str:
    return (value or _date.today().isoformat())[:10]


# ------------------------------------------------------------------ sources
@mcp.tool()
def list_sources() -> dict[str, Any]:
    """Every data source FitPilot knows: kind (file export, official API, or unofficial portal login),
    whether it is ready, how to set it up, and how much data it has contributed."""
    def work(store: Store) -> dict[str, Any]:
        overview = store.overview()
        return {
            "sources": connectors.status(store),
            "not_available": connectors.NOT_AVAILABLE,
            "data_from": overview["first_date"], "data_to": overview["last_date"],
            "units": config.units(), "database": overview["database"],
        }
    return _run(work)


@mcp.tool()
def import_file(source: str, path: str, unit: str | None = None, mapping: dict[str, str] | None = None) -> dict[str, Any]:
    """Import an export file from this computer. Safe to repeat; rows are upserted.

    source: apple_health (export.zip or export.xml), samsung_health (exported folder or zip),
      sugarwod (workouts.csv), btwb (results csv), strength_csv (date, exercise, weight, reps),
      runs_csv (date, distance, duration), daily_csv (date + steps/sleep_hours/resting_hr/hrv_ms/stress/weight).
    unit: 'lb' or 'kg' for strength files, 'mi' or 'km' for run files; default follows FITPILOT_UNITS.
    mapping: for the generic CSV sources, map a field to the file's column name,
      e.g. {"exercise": "Movement", "weight": "Load (kg)"}.
    """
    return _run(lambda store: connectors.import_file(store, source, path, unit=unit, mapping=mapping).as_dict())


@mcp.tool()
def sync_source(source: str, days: int = 30) -> dict[str, Any]:
    """Pull the last `days` days from an online source: google_health (Fitbit, Pixel Watch), strava,
    or orangetheory (unofficial, opt-in). One-time sign-in for the API sources: `fitpilot auth <source>`."""
    return _run(lambda store: connectors.sync(store, source, days=days).as_dict())


@mcp.tool()
def clear_source(source: str) -> dict[str, Any]:
    """Delete everything one source contributed (for example 'demo'). Other sources are untouched."""
    return _run(lambda store: {"source": source, "rows_deleted": store.clear_source(source)})


@mcp.tool()
def load_demo_data() -> dict[str, Any]:
    """Load one year of synthetic data under the source name 'demo', to try the tools before
    connecting real accounts. Remove it afterwards with clear_source('demo')."""
    return _run(lambda store: demo.load(store).as_dict())


# ---------------------------------------------------------------- manual log
@mcp.tool()
def log_strength_set(exercise: str, weight: float, reps: int, date: str | None = None, unit: str | None = None) -> dict[str, Any]:
    """Record one lifted set by hand (for apps with no export). unit is 'lb' or 'kg'; date defaults to today."""
    def work(store: Store) -> dict[str, Any]:
        used = unit or units.weight_unit(config.units())
        day = _day(date)
        name = canonical_exercise(exercise)
        index = len(store.sets(exercise=name, start=day, end=day))
        store.add_sets([{
            "source": "manual", "local_date": day, "exercise": name, "raw_exercise": exercise,
            "weight_kg": units.to_kg(weight, used), "reps": reps, "set_index": index,
        }])
        return {"logged": {"exercise": name, "weight": weight, "unit": used, "reps": reps, "date": day}}
    return _run(work)


@mcp.tool()
def log_run(distance: float, duration: str, date: str | None = None, unit: str | None = None) -> dict[str, Any]:
    """Record one run by hand. duration is 'mm:ss' or 'h:mm:ss'; unit is 'mi' or 'km'; date defaults to today."""
    def work(store: Store) -> dict[str, Any]:
        used = unit or units.distance_unit(config.units())
        parts = [float(p) for p in duration.split(":")]
        seconds = sum(p * 60 ** i for i, p in enumerate(reversed(parts)))
        day = _day(date)
        store.add_workouts([{
            "id": f"manual:run:{day}:{distance}:{seconds}", "source": "manual", "activity_type": "run",
            "start_time": f"{day}T12:00:00", "local_date": day, "duration_s": seconds,
            "distance_m": units.to_metres(distance, used), "name": "Run",
        }])
        miles = units.metres_to_miles(units.to_metres(distance, used))
        return {"logged": {"distance": distance, "unit": used, "duration": duration, "date": day,
                           "mile_time": units.fmt_duration(seconds / miles) if miles else None}}
    return _run(work)


@mcp.tool()
def log_daily_metric(metric: str, value: float, date: str | None = None) -> dict[str, Any]:
    """Record a daily value by hand: steps, sleep_hours, sleep_score, resting_hr, hrv_ms, stress, weight_kg."""
    def work(store: Store) -> dict[str, Any]:
        if metric not in DAILY_METRICS:
            raise ValueError(f"metric must be one of {', '.join(DAILY_METRICS)}")
        store.add_daily([(_day(date), metric, "manual", value)])
        return {"logged": {"metric": metric, "value": value, "date": _day(date)}}
    return _run(work)


# ------------------------------------------------------------------ analysis
@mcp.tool()
def get_summary(period: str = "weekly", start: str | None = None, end: str | None = None) -> dict[str, Any]:
    """Totals and averages per day, week, month or year: workouts, active days, training minutes,
    distance, strength sets, steps, sleep, resting HR, HRV, stress."""
    return _run(summary.summarize, period, start, end)


@mcp.tool(structured_output=False)
def mile_time_progress(period: str = "weekly", start: str | None = None, end: str | None = None, chart: bool = True) -> list[Any]:
    """How long a mile takes, per period: average and best mile time, the fastest run, and the trend.
    Returns the numbers and (by default) a line chart."""
    store = Store()
    try:
        if chart:
            png, data = visuals.mile_time(store, period, start, end)
        else:
            png, data = None, running.mile_progress(store, period, start, end)
        return _with_chart("mile_time", png, data)
    except ValueError as error:
        return [json.dumps({"error": str(error)})]
    finally:
        store.close()


@mcp.tool()
def current_max(exercise: str | None = None, recent_days: int = 90) -> dict[str, Any]:
    """Current max weight per lift: the heaviest load actually lifted (all-time and in the recent
    window), any tested single, and the estimated 1RM. Omit exercise for every lift."""
    return _run(strength.current_max, exercise, recent_days)


@mcp.tool()
def estimate_max(exercise: str | None = None, weight: float | None = None, reps: int | None = None, unit: str | None = None) -> dict[str, Any]:
    """Work out a one-rep max. Either give an exercise (uses recent logged sets) or a weight and reps
    you just lifted. Returns the estimate, its confidence, loads to train at, and how to test it safely."""
    if weight is not None and reps is not None:
        try:
            return strength.estimate_from_set(weight, reps, unit)
        except ValueError as error:
            return {"error": str(error)}
    if not exercise:
        return {"error": "Give an exercise, or a weight and reps."}
    return _run(strength.estimate_max, exercise)


@mcp.tool(structured_output=False)
def strength_progress(exercise: str, period: str = "monthly", start: str | None = None, end: str | None = None, chart: bool = True) -> list[Any]:
    """Estimated 1RM and heaviest lift for one exercise per period, with a chart."""
    store = Store()
    try:
        if chart:
            png, data = visuals.strength_trend(store, exercise, period, start, end)
        else:
            png, data = None, strength.strength_progress(store, exercise, period, start, end)
        return _with_chart("strength", png, data)
    except ValueError as error:
        return [json.dumps({"error": str(error)})]
    finally:
        store.close()


@mcp.tool(structured_output=False)
def progress_chart(metric: str, period: str = "weekly", start: str | None = None, end: str | None = None) -> list[Any]:
    """Chart any tracked measure over time. metric: steps, sleep_hours, resting_hr, hrv_ms, stress,
    training_minutes, workouts, distance, run_distance, calories, strength_sets, active_days."""
    store = Store()
    try:
        png, data = visuals.metric_trend(store, metric, period, start, end)
        return _with_chart(f"progress_{metric}", png, data)
    except ValueError as error:
        return [json.dumps({"error": str(error)})]
    finally:
        store.close()


@mcp.tool()
def focus_recommendations() -> dict[str, Any]:
    """Where to focus next, from the last four weeks against the four before: each area comes with the
    numbers behind it, why it matters, and example workouts."""
    return _run(focus.focus_recommendations)


@mcp.tool(structured_output=False)
def recovery_impact(start: str | None = None, end: str | None = None, chart_factor: str = "sleep_hours") -> list[Any]:
    """How sleep, stress, HRV and resting heart rate line up with performance (run pace and estimated
    1RM against your own recent normal). chart_factor: sleep_hours, stress, hrv_ms or resting_hr."""
    store = Store()
    try:
        png, data = visuals.recovery_scatter(store, chart_factor, start, end)
        for factor in data.get("factors", []):
            factor.pop("pairs", None)  # keep the reply small; the chart shows them
        return _with_chart(f"recovery_{chart_factor}", png, data)
    except ValueError as error:
        return [json.dumps({"error": str(error)})]
    finally:
        store.close()


# ------------------------------------------------------------------- output
@mcp.tool()
def generate_report(year: int | None = None, start: str | None = None, end: str | None = None) -> dict[str, Any]:
    """Create the downloadable PDF progress report: headline numbers, activity by month, mile time,
    current and estimated maxes, sleep/stress impact and focus areas. Give a year, or a start and end;
    the default is the latest 12 months. Returns the file path."""
    return _run(lambda store: report.generate_pdf(store, start=start, end=end, year=year))


@mcp.tool()
def export_data(format: str = "csv", start: str | None = None, end: str | None = None) -> dict[str, Any]:
    """Download the raw stored data: 'csv' (a zip with one file per table) or 'json'. Returns the file path."""
    return _run(lambda store: report.export_data(store, format, start, end))


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
