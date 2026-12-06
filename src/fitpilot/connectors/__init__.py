"""Connector registry.

Three kinds of connector:
  file    you export a file from the app and FitPilot reads it (no credentials)
  api     an official API with OAuth sign-in
  portal  no public API; signs in to the app's own backend with your login
          (unofficial, opt-in, read-only)

To add a source, write a module with INFO plus import_path() or sync(), and
register it below. Everything it writes goes through Store, so the analytics
pick it up with no further changes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..store import Store
from . import apple_health, csv_imports, google_health, orangetheory, samsung_health, strava
from .base import ConnectorError, ImportResult
from .oauth import is_authorized

FILE_SOURCES = {
    "apple_health": lambda store, path, **kw: apple_health.import_path(store, path),
    "samsung_health": lambda store, path, **kw: samsung_health.import_path(store, path),
    "sugarwod": lambda store, path, **kw: csv_imports.import_sugarwod(store, path, unit=kw.get("unit")),
    "btwb": lambda store, path, **kw: csv_imports.import_btwb(store, path),
    "strength_csv": lambda store, path, **kw: csv_imports.import_strength_csv(
        store, path, unit=kw.get("unit"), mapping=kw.get("mapping")),
    "runs_csv": lambda store, path, **kw: csv_imports.import_runs_csv(
        store, path, unit=kw.get("unit"), mapping=kw.get("mapping")),
    "daily_csv": lambda store, path, **kw: csv_imports.import_daily_csv(store, path, mapping=kw.get("mapping")),
}

SYNC_SOURCES = {
    "google_health": google_health.sync,
    "strava": strava.sync,
    "orangetheory": orangetheory.sync,
}

OAUTH_PROVIDERS = {"google_health": google_health.PROVIDER, "strava": strava.PROVIDER}

INFO: dict[str, dict[str, str]] = {
    "apple_health": apple_health.INFO,
    "samsung_health": samsung_health.INFO,
    "google_health": google_health.INFO,
    "strava": strava.INFO,
    "orangetheory": orangetheory.INFO,
    **csv_imports.INFO,
}

NOT_AVAILABLE = {
    "fitbit": "The Fitbit Web API was switched off on 30 October 2026. Fitbit data now comes through "
    "the Google Health API: use source 'google_health'.",
    "google_fit": "The Google Fit REST API is deprecated. Use 'google_health' for current data, or export "
    "old history with Google Takeout and import it with 'daily_csv'.",
    "garmin": "No connector yet. Turn on Garmin's auto-upload to Strava and use source 'strava'.",
    "wodify": "No connector yet. If you can get your results as a CSV, import it with 'strength_csv'.",
}


def import_file(store: Store, source: str, path: str | Path, **kwargs: Any) -> ImportResult:
    source = source.strip().lower()
    if source not in FILE_SOURCES:
        hint = NOT_AVAILABLE.get(source) or f"File sources: {', '.join(FILE_SOURCES)}."
        raise ConnectorError(f"'{source}' is not a file source. {hint}")
    return FILE_SOURCES[source](store, path, **kwargs)


def sync(store: Store, source: str, days: int = 30) -> ImportResult:
    source = source.strip().lower()
    if source not in SYNC_SOURCES:
        hint = NOT_AVAILABLE.get(source) or f"Sync sources: {', '.join(SYNC_SOURCES)}."
        raise ConnectorError(f"'{source}' cannot be synced. {hint}")
    return SYNC_SOURCES[source](store, days=days)


def status(store: Store) -> list[dict[str, Any]]:
    """Every source: what kind it is, whether it is ready, how much data it has."""
    import os

    data = store.overview()["sources"]
    out = []
    for name, info in INFO.items():
        entry: dict[str, Any] = {"source": name, **info, "data": data.get(name, {})}
        if name in OAUTH_PROVIDERS:
            provider = OAUTH_PROVIDERS[name]
            configured = bool(os.environ.get(provider.client_id_env))
            entry["ready"] = configured and is_authorized(provider)
            entry["state"] = (
                "connected" if entry["ready"] else "credentials set, sign-in needed" if configured else "not configured"
            )
            entry["last_sync"] = store.get_state(name, "last_sync")
        elif name == "orangetheory":
            from .. import config

            enabled = config.flag("FITPILOT_ENABLE_ORANGETHEORY")
            entry["ready"] = enabled and bool(os.environ.get("OTF_EMAIL"))
            entry["state"] = "enabled" if entry["ready"] else "off (opt-in)"
            entry["last_sync"] = store.get_state(name, "last_sync")
        else:
            entry["ready"] = True
            entry["state"] = "ready (import a file)"
        out.append(entry)
    for name, rows in data.items():
        if name not in INFO:
            out.append({"source": name, "kind": "manual", "label": name, "ready": True, "state": "has data", "data": rows})
    return out


__all__ = [
    "ConnectorError", "ImportResult", "import_file", "sync", "status",
    "FILE_SOURCES", "SYNC_SOURCES", "OAUTH_PROVIDERS", "INFO", "NOT_AVAILABLE",
]
