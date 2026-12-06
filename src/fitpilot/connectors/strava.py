"""Strava: official API v3. Also a practical bridge for other devices, since
Garmin, Polar, Coros, Wahoo, Zwift and Peloton can all auto-upload to Strava."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from ..store import Store
from .base import ConnectorError, ImportResult, classify_activity
from .oauth import Provider, access_token

SOURCE = "strava"
BASE = "https://www.strava.com/api/v3"

PROVIDER = Provider(
    name=SOURCE,
    auth_url="https://www.strava.com/oauth/authorize",
    token_url="https://www.strava.com/oauth/token",
    scopes=["read", "activity:read_all"],
    scope_separator=",",
    client_id_env="STRAVA_CLIENT_ID",
    client_secret_env="STRAVA_CLIENT_SECRET",
    extra_auth_params={"approval_prompt": "auto"},
)

INFO = {
    "kind": "api",
    "label": "Strava (also bridges Garmin, Polar, Coros, Wahoo, Zwift, Peloton)",
    "setup": "Create an API application at strava.com/settings/api with callback domain 127.0.0.1, "
    "set STRAVA_CLIENT_ID / STRAVA_CLIENT_SECRET, then run: fitpilot auth strava",
}

_TYPES = {
    "Run": "run", "TrailRun": "run", "VirtualRun": "run", "Walk": "walk", "Hike": "hike",
    "Ride": "cycle", "VirtualRide": "cycle", "MountainBikeRide": "cycle", "GravelRide": "cycle",
    "EBikeRide": "cycle", "Swim": "swim", "Rowing": "row", "VirtualRow": "row",
    "WeightTraining": "strength", "Crossfit": "crossfit", "HighIntensityIntervalTraining": "hiit",
    "Workout": "hiit", "Yoga": "yoga", "Pilates": "yoga",
}


def map_activity(a: dict[str, Any]) -> dict[str, Any]:
    kind = a.get("sport_type") or a.get("type") or ""
    start_utc = a["start_date"].replace("Z", "+00:00")
    local = a.get("start_date_local") or a["start_date"]
    return {
        "id": f"{SOURCE}:{a['id']}",
        "source": SOURCE,
        "activity_type": _TYPES.get(kind) or classify_activity(kind),
        "start_time": start_utc,
        "local_date": local[:10],
        "duration_s": a.get("moving_time") or a.get("elapsed_time"),
        "distance_m": a.get("distance") or None,
        "calories": a.get("calories"),
        "avg_hr": a.get("average_heartrate"),
        "max_hr": a.get("max_heartrate"),
        "name": a.get("name"),
        "extra": {"elevation_gain_m": a.get("total_elevation_gain"), "strava_type": kind},
    }


def sync(store: Store, days: int = 30, client: httpx.Client | None = None) -> ImportResult:
    client = client or httpx.Client(timeout=60)
    after = int((datetime.now(timezone.utc) - timedelta(days=days)).timestamp())
    workouts: list[dict[str, Any]] = []
    page = 1
    while True:
        token = access_token(PROVIDER, client)
        response = client.get(
            f"{BASE}/athlete/activities",
            params={"after": after, "per_page": 200, "page": page},
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status_code == 429:
            raise ConnectorError("Strava rate limit reached. Try again in 15 minutes.")
        if response.status_code >= 400:
            raise ConnectorError(f"Strava request failed ({response.status_code}): {response.text[:200]}")
        batch = response.json()
        workouts += [map_activity(a) for a in batch]
        if len(batch) < 200:
            break
        page += 1
    result = ImportResult(SOURCE, workouts=store.add_workouts(workouts))
    store.set_state(SOURCE, "last_sync", datetime.now(timezone.utc).isoformat())
    return result
