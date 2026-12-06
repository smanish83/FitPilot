"""Google Health API: Fitbit devices, Pixel Watch and the Google Health app.

Status as of December 2026:
  * The Fitbit Web API was switched off on 30 October 2026. Fitbit data now comes
    only through the Google Health API (health.googleapis.com, Google OAuth 2.0).
  * All of its scopes are classed as Restricted by Google, so your own Google
    Cloud project needs the API enabled and you as a test user.
  * The older Google Fit REST API is deprecated; for old Google Fit history use
    Google Takeout and the daily_csv importer.

EXPERIMENTAL: written against Google's published reference, not yet run against
a live account. Steps and sleep follow documented response shapes. Exercise
distance and the daily resting-HR / HRV types are read defensively because their
payloads were not shown in the reference pages used; the sync result lists what
was and was not recognised so the mapping can be confirmed on first real use.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator

import httpx

from ..store import Store
from .base import ConnectorError, ImportResult, classify_activity
from .oauth import Provider, access_token

SOURCE = "google_health"
BASE = "https://health.googleapis.com/v4/users/me/dataTypes"
_SCOPE = "https://www.googleapis.com/auth/googlehealth"

PROVIDER = Provider(
    name=SOURCE,
    auth_url="https://accounts.google.com/o/oauth2/v2/auth",
    token_url="https://oauth2.googleapis.com/token",
    scopes=[
        f"{_SCOPE}.activity_and_fitness.readonly",
        f"{_SCOPE}.sleep.readonly",
        f"{_SCOPE}.health_metrics_and_measurements.readonly",
    ],
    client_id_env="GOOGLE_HEALTH_CLIENT_ID",
    client_secret_env="GOOGLE_HEALTH_CLIENT_SECRET",
    extra_auth_params={"access_type": "offline", "prompt": "consent"},
)

INFO = {
    "kind": "api",
    "label": "Google Health (Fitbit, Pixel Watch)",
    "setup": "Create a Google Cloud project, enable the Google Health API, create an OAuth client "
    "(Web application, redirect URI http://127.0.0.1:8765/callback), add yourself as a test user, "
    "set GOOGLE_HEALTH_CLIENT_ID / GOOGLE_HEALTH_CLIENT_SECRET, then run: fitpilot auth google_health",
}


def _civil_date(interval: dict[str, Any], which: str = "Start") -> str | None:
    """Local calendar date of an interval. Accepts a civil time given as an ISO
    string or as a {date: {year, month, day}} object, else falls back to the
    physical time plus its UTC offset."""
    civil = interval.get(f"civil{which}Time")
    if isinstance(civil, str) and len(civil) >= 10:
        return civil[:10]
    if isinstance(civil, dict):
        d = civil.get("date", civil)
        if all(k in d for k in ("year", "month", "day")):
            return f"{int(d['year']):04d}-{int(d['month']):02d}-{int(d['day']):02d}"
    physical = interval.get(f"{which.lower()}Time")
    if not isinstance(physical, str):
        return None
    try:
        moment = datetime.fromisoformat(physical.replace("Z", "+00:00"))
    except ValueError:
        return physical[:10]
    offset = interval.get(f"{which.lower()}UtcOffset")
    if isinstance(offset, str) and offset.endswith("s"):
        try:
            moment = moment.astimezone(timezone(timedelta(seconds=float(offset[:-1]))))
        except ValueError:
            pass
    return moment.date().isoformat()


def _physical(interval: dict[str, Any], which: str) -> datetime | None:
    value = interval.get(f"{which}Time")
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _distance_m(payload: Any) -> float | None:
    """Find a distance whose key states its unit (…Millimeters, …Meters, …Km)."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            low = key.lower()
            if "distance" in low and isinstance(value, (int, float, str)):
                try:
                    number = float(value)
                except ValueError:
                    continue
                if low.endswith("millimeters"):
                    return number / 1000.0
                if low.endswith("meters"):
                    return number
                if low.endswith(("km", "kilometers")):
                    return number * 1000.0
            found = _distance_m(value)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _distance_m(item)
            if found is not None:
                return found
    return None


def _first_number(payload: Any, hints: tuple[str, ...]) -> float | None:
    if isinstance(payload, dict):
        for key, value in payload.items():
            if any(h in key.lower() for h in hints) and isinstance(value, (int, float, str)):
                try:
                    return float(value)
                except ValueError:
                    pass
            found = _first_number(value, hints)
            if found is not None:
                return found
    return None


class GoogleHealth:
    def __init__(self, client: httpx.Client | None = None):
        self.client = client or httpx.Client(timeout=60)

    def _get(self, data_type: str, params: dict[str, Any]) -> dict[str, Any]:
        for attempt in (0, 1):
            token = access_token(PROVIDER, self.client, force_refresh=bool(attempt))
            response = self.client.get(
                f"{BASE}/{data_type}/dataPoints",
                params=params,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            )
            if response.status_code != 401:
                break
        if response.status_code == 403:
            raise ConnectorError(
                f"Google Health refused '{data_type}' (403). Check that the Google Health API is "
                "enabled for your project and that you granted this scope at sign-in."
            )
        if response.status_code >= 400:
            raise ConnectorError(f"Google Health '{data_type}' failed ({response.status_code}): {response.text[:200]}")
        return response.json()

    def points(self, data_type: str, filter_expr: str, page_size: int) -> Iterator[dict[str, Any]]:
        params: dict[str, Any] = {"filter": filter_expr, "pageSize": page_size}
        while True:
            body = self._get(data_type, params)
            yield from body.get("dataPoints", [])
            if not body.get("nextPageToken"):
                return
            params["pageToken"] = body["nextPageToken"]


def sync(store: Store, days: int = 30, client: httpx.Client | None = None) -> ImportResult:
    api = GoogleHealth(client)
    since = (date.today() - timedelta(days=days)).isoformat()
    result = ImportResult(SOURCE)
    daily: list[tuple[str, str, str, float]] = []

    # Steps arrive as many small intervals; add them up per local day.
    steps: dict[str, float] = defaultdict(float)
    for point in api.points("steps", f'steps.interval.civil_start_time >= "{since}T00:00:00"', 10000):
        item = point.get("steps", {})
        day = _civil_date(item.get("interval", {}))
        if day and item.get("count") is not None:
            steps[day] += float(item["count"])
    daily += [(d, "steps", SOURCE, v) for d, v in steps.items()]

    sleep: dict[str, float] = defaultdict(float)
    for point in api.points("sleep", f'sleep.interval.civil_end_time >= "{since}"', 25):
        item = point.get("sleep", {})
        day = _civil_date(item.get("interval", {}), "End")
        minutes = (item.get("summary") or {}).get("minutesAsleep")
        if day and minutes is not None:
            sleep[day] += float(minutes) / 60.0
    daily += [(d, "sleep_hours", SOURCE, round(h, 2)) for d, h in sleep.items() if 0.5 <= h <= 16]

    workouts = []
    no_distance = 0
    for point in api.points("exercise", f'exercise.interval.civil_start_time >= "{since}T00:00:00"', 25):
        item = point.get("exercise", {})
        interval = item.get("interval", {})
        start, end = _physical(interval, "start"), _physical(interval, "end")
        day = _civil_date(interval)
        if not (start and day):
            continue
        label = str(item.get("exerciseType", ""))
        distance = _distance_m(item)
        no_distance += distance is None
        workouts.append({
            "id": f"{SOURCE}:{point.get('name') or start.isoformat()}",
            "source": SOURCE, "activity_type": classify_activity(label),
            "start_time": start.isoformat(), "local_date": day,
            "duration_s": (end - start).total_seconds() if end else None,
            "distance_m": distance, "name": label.replace("_", " ").title() or None,
        })
    if workouts and no_distance == len(workouts):
        result.notes.append(
            "Exercises synced, but no distance field was recognised in the response. "
            "Run pace needs distance: check one raw exercise data point and extend _distance_m."
        )

    # Daily summaries. The type names follow the API's kebab-case convention.
    for data_type, field, metric, hints in (
        ("daily-resting-heart-rate", "daily_resting_heart_rate", "resting_hr", ("beatsperminute", "bpm")),
        ("daily-heart-rate-variability", "daily_heart_rate_variability", "hrv_ms", ("millis", "rmssd")),
    ):
        try:
            count = 0
            for point in api.points(data_type, f'{field}.date >= "{since}"', 1000):
                payload = next((v for k, v in point.items() if isinstance(v, dict) and k != "dataSource"), {})
                raw_day = payload.get("date")
                day = _civil_date({"civilStartTime": raw_day}) if raw_day else None
                value = _first_number(payload, hints)
                if day and value is not None:
                    daily.append((day, metric, SOURCE, value))
                    count += 1
            if not count:
                result.notes.append(f"{data_type}: no values recognised.")
        except ConnectorError as error:
            result.notes.append(f"{data_type}: skipped ({error})")

    result.workouts = store.add_workouts(workouts)
    result.daily_metrics = store.add_daily(daily)
    store.set_state(SOURCE, "last_sync", datetime.now(timezone.utc).isoformat())
    return result
