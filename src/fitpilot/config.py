"""Paths and settings. Everything is local; nothing leaves the machine except
the calls a connector makes to the service it syncs from."""

from __future__ import annotations

import os
from pathlib import Path


def home() -> Path:
    path = Path(os.environ.get("FITPILOT_HOME") or Path.home() / ".fitpilot")
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return home() / "fitpilot.db"


def tokens_path() -> Path:
    return home() / "tokens.json"


def output_dir(kind: str) -> Path:
    """kind is 'reports', 'charts' or 'exports'."""
    path = home() / kind
    path.mkdir(parents=True, exist_ok=True)
    return path


def units() -> str:
    value = os.environ.get("FITPILOT_UNITS", "imperial").strip().lower()
    return "metric" if value == "metric" else "imperial"


def source_priority() -> list[str]:
    raw = os.environ.get("FITPILOT_SOURCE_PRIORITY", "")
    return [s.strip() for s in raw.split(",") if s.strip()]


def flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}
