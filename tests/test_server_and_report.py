import asyncio
import json
import zipfile

from fitpilot import report
from fitpilot.server import mcp

EXPECTED_TOOLS = {
    "list_sources", "import_file", "sync_source", "clear_source", "load_demo_data",
    "log_strength_set", "log_run", "log_daily_metric", "get_summary", "mile_time_progress",
    "current_max", "estimate_max", "strength_progress", "progress_chart",
    "focus_recommendations", "recovery_impact", "generate_report", "export_data",
}


def call(name, **arguments):
    """Call a tool through the MCP server object, the way a client request would."""
    result = asyncio.run(mcp.call_tool(name, arguments))
    assert not result.is_error, result.content
    return result.content


def data(content):
    return json.loads(content[0].text)


def test_every_tool_is_registered_and_described():
    tools = asyncio.run(mcp.list_tools())
    assert {t.name for t in tools} == EXPECTED_TOOLS
    assert all(t.description and len(t.description) > 40 for t in tools)


def test_pdf_report_and_exports(demo_store, tmp_path):
    out = report.generate_pdf(demo_store, year=2026, path=tmp_path / "r.pdf")
    pdf = (tmp_path / "r.pdf").read_bytes()
    assert pdf.startswith(b"%PDF") and len(pdf) > 50_000 and out["pages"] >= 3
    assert out["start"] == "2026-01-01" and out["end"] == "2026-11-30"   # clipped to the data

    exported = report.export_data(demo_store, "csv", path=tmp_path / "d.zip")
    with zipfile.ZipFile(tmp_path / "d.zip") as archive:
        assert set(archive.namelist()) == {"workouts.csv", "strength_sets.csv", "benchmarks.csv", "daily_metrics.csv"}
        assert archive.read("workouts.csv").decode().count("\n") == exported["rows"]["workouts"] + 1
    as_json = report.export_data(demo_store, "json", path=tmp_path / "d.json")
    assert len(json.loads((tmp_path / "d.json").read_text())["strength_sets"]) == as_json["rows"]["strength_sets"]
    assert "error" in report.export_data(demo_store, "pdf")


def test_report_on_empty_store_is_a_message_not_a_crash(store):
    assert "error" in report.generate_pdf(store)


def test_report_for_a_year_with_no_data_is_a_message(demo_store):
    assert "error" in report.generate_pdf(demo_store, year=2020)


def test_tools_end_to_end(isolated_home):
    loaded = data(call("load_demo_data"))
    assert loaded["workouts"] > 250 and loaded["source"] == "demo"

    sources = data(call("list_sources"))
    by_name = {s["source"]: s for s in sources["sources"]}
    assert by_name["apple_health"]["kind"] == "file" and by_name["orangetheory"]["state"] == "off (opt-in)"
    assert by_name["demo"]["data"]["workouts"]["rows"] == loaded["workouts"]
    assert "fitbit" in sources["not_available"]

    mile = call("mile_time_progress", period="monthly")
    assert data(mile)["trend"]["direction"] == "faster"
    assert mile[1].type == "image" and mile[1].mime_type == "image/png"      # the chart travels with the numbers
    assert data(call("mile_time_progress", period="monthly", chart=False)).get("chart_file") is None

    assert data(call("current_max", exercise="squat"))["lifts"][0]["exercise"] == "Back Squat"
    assert data(call("estimate_max", exercise="deadlift"))["confidence"] == "high"
    assert data(call("estimate_max", weight=225, reps=5))["estimated_1rm"] == 258
    assert "error" in data(call("estimate_max"))

    assert call("strength_progress", exercise="bench")[1].type == "image"
    assert call("progress_chart", metric="sleep_hours", period="monthly")[1].type == "image"
    assert "available" in data(call("progress_chart", metric="mood"))
    recovery = call("recovery_impact")
    assert "More sleep" in data(recovery)["headline"] and recovery[1].type == "image"
    assert "pairs" not in data(recovery)["factors"][0]
    assert data(call("focus_recommendations"))["focus_areas"]
    assert data(call("get_summary", period="yearly"))["points"]

    made = data(call("generate_report"))
    assert made["path"].endswith(".pdf") and str(isolated_home) in made["path"]
    assert data(call("export_data", format="json"))["rows"]["workouts"] == loaded["workouts"]


def test_manual_logging_and_errors(isolated_home):
    assert data(call("log_strength_set", exercise="bench", weight=185, reps=5, date="2026-11-02"))["logged"]["exercise"] == "Bench Press"
    assert data(call("log_run", distance=3.1, duration="27:54", date="2026-11-02"))["logged"]["mile_time"] == "9:00"
    assert data(call("log_daily_metric", metric="sleep_hours", value=7.5, date="2026-11-02"))["logged"]["value"] == 7.5
    assert "error" in data(call("log_daily_metric", metric="mood", value=3))
    assert data(call("current_max"))["lifts"][0]["all_time_heaviest"]["weight"] == 185

    assert "error" in data(call("import_file", source="apple_health", path="/nonexistent/export.zip"))
    assert "google_health" in data(call("sync_source", source="fitbit"))["error"]
    assert "off by default" in data(call("sync_source", source="orangetheory"))["error"]
    assert "period must be" in data(call("get_summary", period="hourly"))["error"]
    assert data(call("clear_source", source="manual"))["rows_deleted"] == 3
