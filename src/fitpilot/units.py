"""Unit conversion and formatting. The store keeps SI units (kg, metres, seconds)."""

from __future__ import annotations

KG_PER_LB = 0.45359237
M_PER_MILE = 1609.344
M_PER_KM = 1000.0


def to_kg(value: float, unit: str) -> float:
    unit = (unit or "").strip().lower()
    if unit in {"lb", "lbs", "pound", "pounds", "imperial"}:
        return value * KG_PER_LB
    return value


def from_kg(value_kg: float, system: str) -> float:
    return value_kg / KG_PER_LB if system == "imperial" else value_kg


def weight_unit(system: str) -> str:
    return "lb" if system == "imperial" else "kg"


def to_metres(value: float, unit: str) -> float:
    unit = (unit or "").strip().lower()
    if unit in {"mi", "mile", "miles"}:
        return value * M_PER_MILE
    if unit in {"km", "kilometer", "kilometers", "kilometre", "kilometres"}:
        return value * M_PER_KM
    if unit in {"ft", "feet"}:
        return value * 0.3048
    if unit in {"yd", "yard", "yards"}:
        return value * 0.9144
    if unit in {"cm"}:
        return value / 100.0
    return value


def metres_to_miles(metres: float) -> float:
    return metres / M_PER_MILE


def distance_display(metres: float, system: str) -> float:
    return metres / M_PER_MILE if system == "imperial" else metres / M_PER_KM


def distance_unit(system: str) -> str:
    return "mi" if system == "imperial" else "km"


def fmt_duration(seconds: float | None) -> str:
    """612 -> '10:12', 3725 -> '1:02:05'."""
    if seconds is None:
        return "-"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def round_to(value: float, step: float) -> float:
    return round(value / step) * step
