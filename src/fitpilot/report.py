"""Downloadable output: a PDF progress report, and raw data as CSV or JSON."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import __version__, config, units, visuals
from .analytics import focus, recovery, strength, summary
from .store import Store

INK = colors.HexColor("#191919")
MUTED = colors.HexColor("#666666")
RULE = colors.HexColor("#dddddd")
BAND = colors.HexColor("#f4f6f9")
ACCENT = colors.HexColor("#257de0")


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("title", parent=base["Title"], fontSize=24, leading=28, textColor=INK, alignment=0, spaceAfter=4),
        "sub": ParagraphStyle("sub", parent=base["Normal"], fontSize=10.5, leading=14, textColor=MUTED, spaceAfter=14),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], fontSize=14, leading=18, textColor=INK, spaceBefore=14, spaceAfter=6),
        "body": ParagraphStyle("body", parent=base["Normal"], fontSize=10, leading=14, textColor=INK, spaceAfter=6),
        "small": ParagraphStyle("small", parent=base["Normal"], fontSize=8.5, leading=11.5, textColor=MUTED, spaceAfter=4),
        "cell": ParagraphStyle("cell", parent=base["Normal"], fontSize=9, leading=11.5, textColor=INK),
        "tile_value": ParagraphStyle("tile_value", parent=base["Normal"], fontSize=17, leading=20, textColor=INK, fontName="Helvetica-Bold"),
        "tile_label": ParagraphStyle("tile_label", parent=base["Normal"], fontSize=8.5, leading=11, textColor=MUTED),
    }


def _table(rows: list[list[Any]], widths: list[float] | None = None, numeric_from: int = 1) -> Table:
    table = Table(rows, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TEXTCOLOR", (0, 0), (-1, 0), MUTED),
        ("TEXTCOLOR", (0, 1), (-1, -1), INK),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, RULE),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, RULE),
        ("ALIGN", (numeric_from, 0), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
    ]))
    return table


def _tiles(items: list[tuple[str, str]], st: dict[str, ParagraphStyle]) -> Table:
    cells = [[Paragraph(value, st["tile_value"]), Paragraph(label, st["tile_label"])] for label, value in items]
    per_row = 4
    rows = [cells[i:i + per_row] for i in range(0, len(cells), per_row)]
    for row in rows:
        row += [""] * (per_row - len(row))
    table = Table(rows, colWidths=[1.75 * inch] * per_row)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), BAND),
        ("BOX", (0, 0), (-1, -1), 6, colors.white),
        ("INNERGRID", (0, 0), (-1, -1), 6, colors.white),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    return table


def _chart(png: bytes | None) -> list[Any]:
    if not png:
        return []
    return [Image(io.BytesIO(png), width=7.0 * inch, height=7.0 * inch * 4.2 / 8), Spacer(1, 6)]


def _footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(MUTED)
    canvas.drawString(0.75 * inch, 0.5 * inch, f"FitPilot {__version__} progress report")
    canvas.drawRightString(letter[0] - 0.75 * inch, 0.5 * inch, f"Page {doc.page}")
    canvas.restoreState()


def generate_pdf(
    store: Store, start: str | None = None, end: str | None = None,
    year: int | None = None, path: str | Path | None = None,
) -> dict[str, Any]:
    """Write the progress report. Give a year, or a start/end; default is the
    most recent 12 months of data."""
    first, last = store.date_range()
    if not last:
        return {"error": "The store is empty. Import or sync a source first."}
    if year:
        start, end = f"{year}-01-01", f"{year}-12-31"
    if not end:
        end = last
    if not start:
        d = date.fromisoformat(end)
        start = d.replace(year=d.year - 1).isoformat() if not (d.month == 2 and d.day == 29) else d.replace(year=d.year - 1, day=28).isoformat()
    start, end = max(start, first), min(end, last)
    if start > end:
        return {"error": f"No data in that period. Stored data runs from {first} to {last}."}
    system = config.units()
    dist_unit, wt_unit = units.distance_unit(system), units.weight_unit(system)
    st = _styles()

    monthly = summary.summarize(store, "monthly", start, end)["points"]
    workouts = store.workouts(start, end)
    sets = store.sets(start=start, end=end)
    sources = sorted({w["source"] for w in workouts} | {s["source"] for s in sets})
    active_days = len({w["local_date"] for w in workouts} | {s["local_date"] for s in sets})
    hours = sum((w.get("duration_s") or 0) for w in workouts) / 3600
    distance = units.distance_display(sum((w.get("distance_m") or 0) for w in workouts), system)
    steps = list(store.daily("steps", start, end).values())
    sleep = list(store.daily("sleep_hours", start, end).values())

    story: list[Any] = [
        Paragraph("Progress report", st["title"]),
        Paragraph(
            f"{start} to {end}  ·  generated {datetime.now():%Y-%m-%d}  ·  sources: {', '.join(sources) or 'none'}",
            st["sub"],
        ),
        _tiles([
            ("Workouts", f"{len(workouts):,}"),
            ("Active days", f"{active_days:,}"),
            ("Training hours", f"{hours:,.0f}"),
            (f"Distance ({dist_unit})", f"{distance:,.0f}"),
            ("Strength sets", f"{len(sets):,}"),
            ("Avg steps / day", f"{sum(steps) / len(steps):,.0f}" if steps else "-"),
            ("Avg sleep (h)", f"{sum(sleep) / len(sleep):.1f}" if sleep else "-"),
            ("Months covered", f"{len(monthly)}"),
        ], st),
    ]

    # ---- activity by month
    png, _ = visuals.metric_trend(store, "training_minutes", "monthly", start, end)
    story.append(KeepTogether([Paragraph("Activity by month", st["h2"])] + _chart(png)))
    rows = [["Month", "Workouts", "Active days", "Minutes", f"Distance ({dist_unit})", "Strength sets", "Avg steps", "Avg sleep"]]
    for p in monthly:
        rows.append([
            p["period"], p["workouts"], p["active_days"], f"{p['training_minutes']:,}", f"{p['distance']:,.1f}",
            p["strength_sets"], f"{p['avg_steps']:,.0f}" if "avg_steps" in p else "-",
            f"{p['avg_sleep_hours']:.1f}" if "avg_sleep_hours" in p else "-",
        ])
    story.append(_table(rows))

    # ---- running
    png, mile = visuals.mile_time(store, "monthly", start, end)
    story.append(KeepTogether([Paragraph("Running: how long a mile takes", st["h2"])] + _chart(png)))
    if png:
        lines = []
        if mile.get("trend"):
            t = mile["trend"]
            lines.append(
                f"Average mile went from <b>{t['from']}</b> to <b>{t['to']}</b> "
                f"({abs(t['seconds_per_mile_change'])} seconds {t['direction']}, {abs(t['percent'])}%)."
            )
        if mile.get("best_effort"):
            b = mile["best_effort"]
            lines.append(f"Fastest run: <b>{b['mile']}</b> per mile over {b['over_miles']} miles on {b['date']}.")
        story.append(Paragraph(" ".join(lines), st["body"]))
        story.append(Paragraph(mile["definition"], st["small"]))
    else:
        story.append(Paragraph("No runs with distance and duration in this period.", st["body"]))

    # ---- strength
    maxes = strength.current_max(store)["lifts"][:8]
    if maxes:
        rows = [["Lift", f"Heaviest ever ({wt_unit})", "Heaviest, 90 days", "Est. 1RM, 90 days", "Last trained"]]
        for lift in maxes:
            ever, recent = lift["all_time_heaviest"], lift["recent_heaviest"]
            reps = lambda s: f" x {s['reps']}" if s and s["reps"] else ""  # noqa: E731
            rows.append([
                lift["exercise"], f"{ever['weight']:,.0f}{reps(ever)}",
                f"{recent['weight']:,.0f}{reps(recent)}" if recent else "-",
                f"{lift['recent_estimated_1rm']:,.0f}" if lift["recent_estimated_1rm"] else "-",
                lift["last_trained"],
            ])
        story.append(KeepTogether([
            Paragraph("Strength: current and estimated max", st["h2"]),
            _table(rows, widths=[1.9 * inch, 1.35 * inch, 1.35 * inch, 1.35 * inch, 1.05 * inch]),
            Spacer(1, 4),
            Paragraph(
                "Heaviest is a load actually lifted. \"90 days\" columns cover the last 90 days of data. "
                "Estimated 1RM is predicted from multi-rep sets (mean of the Epley and Brzycki formulas) "
                "and is not a tested single.", st["small"]),
        ]))
        for lift in maxes[:2]:
            png, _ = visuals.strength_trend(store, lift["exercise"], "monthly", start, end)
            story += [KeepTogether(_chart(png))] if png else []
    else:
        story.append(Paragraph("Strength: current and estimated max", st["h2"]))
        story.append(Paragraph("No strength sets logged in this period.", st["body"]))

    # ---- recovery
    impact = recovery.recovery_impact(store, start, end)
    png, _ = visuals.recovery_scatter(store, "sleep_hours", start, end)
    story.append(KeepTogether([
        Paragraph("Sleep, stress and performance", st["h2"]),
        Paragraph(impact.get("headline") or impact.get("message", ""), st["body"]),
    ] + _chart(png)))
    usable = [f for f in impact["factors"] if f.get("enough_data")]
    if usable:
        rows = [["Factor", "Days", "r", "Link", "Split at", "Below split", "At or above"]]
        for f in usable:
            rows.append([
                f["label"], f["paired_days"], f"{f['correlation']:+.2f}", f["strength"], f"{f['split_at']:g}",
                recovery._pct(f["avg_score_below_split"]), recovery._pct(f["avg_score_at_or_above_split"]),
            ])
        story.append(KeepTogether([_table(rows, widths=[2.35 * inch, 0.55 * inch, 0.6 * inch, 0.9 * inch, 0.7 * inch, 0.95 * inch, 0.95 * inch])]))
        bands = next((f.get("by_sleep_band") for f in usable if f["factor"] == "sleep_hours"), None)
        if bands:
            story.append(Spacer(1, 8))
            rows = [["Sleep last night", "Training days", "Avg performance vs recent normal"]]
            rows += [[b["band"], b["days"], recovery._pct(b["avg_score"])] for b in bands]
            story.append(_table(rows, widths=[2.2 * inch, 1.4 * inch, 2.6 * inch]))
    story.append(Spacer(1, 6))
    story.append(Paragraph(impact["score_definition"] + " " + impact["caveat"], st["small"]))

    # ---- focus
    plan = focus.focus_recommendations(store)
    heading = [Paragraph("Where to focus next", st["h2"])]
    if plan["focus_areas"]:
        for item in plan["focus_areas"]:
            block = heading + [
                Paragraph(f"<b>{item['area']}</b> &nbsp;<font color='#666666'>({item['priority']} priority)</font>", st["body"]),
                Paragraph(f"{item['finding']} {item['why']}", st["body"]),
            ]
            block += [Paragraph("&bull; " + w, st["cell"]) for w in item["example_workouts"][:3]]
            block.append(Spacer(1, 8))
            story.append(KeepTogether(block))
            heading = []
        w = plan["window"]
        story.append(Paragraph(f"Based on {w['start']} to {w['end']}, compared with the four weeks before. {plan['note']}", st["small"]))
    else:
        story += heading + [Paragraph(plan.get("message", "No gaps flagged."), st["body"])]

    out_path = Path(path).expanduser() if path else config.output_dir("reports") / f"fitpilot_report_{start}_to_{end}.pdf"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(out_path), pagesize=letter, leftMargin=0.75 * inch, rightMargin=0.75 * inch,
        topMargin=0.7 * inch, bottomMargin=0.8 * inch, title=f"FitPilot progress report {start} to {end}",
        author="FitPilot",
    )
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return {"path": str(out_path), "start": start, "end": end, "pages": doc.page, "format": "pdf"}


def export_data(
    store: Store, fmt: str = "csv", start: str | None = None, end: str | None = None,
    path: str | Path | None = None,
) -> dict[str, Any]:
    """All stored rows for a period as a zip of CSV files, or one JSON file."""
    fmt = fmt.strip().lower()
    if fmt not in {"csv", "json"}:
        return {"error": "fmt must be 'csv' or 'json' (use generate_report for PDF)."}
    tables: dict[str, list[dict[str, Any]]] = {
        "workouts": [{**w, "extra": json.dumps(w["extra"]) if w["extra"] else ""} for w in store.workouts(start, end, dedupe=False)],
        "strength_sets": store.sets(start=start, end=end),
        "benchmarks": store.benchmarks(start, end),
        "daily_metrics": [
            dict(r) for r in store.conn.execute(
                "SELECT * FROM daily_metrics WHERE (? IS NULL OR local_date >= ?) AND (? IS NULL OR local_date <= ?) "
                "ORDER BY local_date, metric", (start, start, end, end))
        ],
    }
    stamp = f"{start or 'all'}_to_{end or 'all'}"
    folder = config.output_dir("exports")
    if fmt == "json":
        out_path = Path(path).expanduser() if path else folder / f"fitpilot_data_{stamp}.json"
        out_path.write_text(json.dumps(tables, indent=2))
    else:
        out_path = Path(path).expanduser() if path else folder / f"fitpilot_data_{stamp}.zip"
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, rows in tables.items():
                buffer = io.StringIO()
                if rows:
                    writer = csv.DictWriter(buffer, fieldnames=list(rows[0].keys()))
                    writer.writeheader()
                    writer.writerows(rows)
                archive.writestr(f"{name}.csv", buffer.getvalue())
    return {"path": str(out_path), "format": fmt, "rows": {k: len(v) for k, v in tables.items()}}


__all__ = ["generate_pdf", "export_data"]
