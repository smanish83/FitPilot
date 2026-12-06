"""The online connectors, exercised against mocked HTTP. Nothing here touches the network."""

import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from fitpilot import config
from fitpilot.connectors import ConnectorError, google_health, oauth, orangetheory, strava


def _save_token(name, expires_in=3600, refresh="refresh-1"):
    config.tokens_path().write_text(json.dumps({
        name: {"access_token": "access-1", "refresh_token": refresh, "expires_at": int(time.time()) + expires_in}
    }))


@pytest.fixture
def creds(monkeypatch):
    for key in ("STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET", "GOOGLE_HEALTH_CLIENT_ID", "GOOGLE_HEALTH_CLIENT_SECRET"):
        monkeypatch.setenv(key, "x")


# ----------------------------------------------------------------- oauth
def test_not_connected_gives_the_command_to_run(creds):
    with pytest.raises(ConnectorError) as error:
        oauth.access_token(strava.PROVIDER)
    assert "fitpilot auth strava" in str(error.value)


def test_expired_token_is_refreshed_and_the_new_refresh_token_kept(creds):
    _save_token("strava", expires_in=-10)
    seen = {}

    def handler(request):
        seen["body"] = request.content.decode()
        return httpx.Response(200, json={"access_token": "access-2", "refresh_token": "refresh-2", "expires_in": 21600})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert oauth.access_token(strava.PROVIDER, client) == "access-2"
    assert "grant_type=refresh_token" in seen["body"] and "refresh-1" in seen["body"]
    stored = json.loads(config.tokens_path().read_text())["strava"]
    assert stored["refresh_token"] == "refresh-2" and stored["expires_at"] > time.time()
    assert oauth.access_token(strava.PROVIDER, client) == "access-2"       # still valid: no second refresh


def test_missing_client_credentials(monkeypatch):
    monkeypatch.delenv("STRAVA_CLIENT_ID", raising=False)
    with pytest.raises(ConnectorError) as error:
        strava.PROVIDER.credentials()
    assert "STRAVA_CLIENT_ID" in str(error.value)


# ---------------------------------------------------------------- strava
def test_strava_sync_maps_activities(store, creds):
    _save_token("strava")
    activities = [
        {"id": 1, "name": "Morning Run", "sport_type": "Run", "start_date": "2026-11-02T12:30:00Z",
         "start_date_local": "2026-11-02T06:30:00Z", "distance": 5000.0, "moving_time": 1500,
         "elapsed_time": 1600, "total_elevation_gain": 20, "average_heartrate": 150.2, "max_heartrate": 171},
        {"id": 2, "name": "Lift", "sport_type": "WeightTraining", "start_date": "2026-11-03T23:00:00Z",
         "start_date_local": "2026-11-03T17:00:00Z", "distance": 0.0, "moving_time": 3000},
    ]

    def handler(request):
        assert request.headers["Authorization"] == "Bearer access-1"
        assert request.url.path == "/api/v3/athlete/activities"
        return httpx.Response(200, json=activities)

    result = strava.sync(store, days=30, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert result.workouts == 2
    run = store.workouts(types=["run"])[0]
    assert run["id"] == "strava:1" and run["local_date"] == "2026-11-02"
    assert run["distance_m"] == 5000 and run["duration_s"] == 1500 and run["avg_hr"] == 150.2
    lift = store.workouts(types=["strength"])[0]
    assert lift["distance_m"] is None                      # 0.0 from Strava means "no distance"
    assert store.get_state("strava", "last_sync")


def test_strava_rate_limit_is_reported(store, creds):
    _save_token("strava")
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(429)))
    with pytest.raises(ConnectorError) as error:
        strava.sync(store, client=client)
    assert "rate limit" in str(error.value)


# --------------------------------------------------------- google health
def test_google_health_civil_date_accepts_every_shape():
    civil = google_health._civil_date
    assert civil({"civilStartTime": "2026-11-02T06:30:00"}) == "2026-11-02"
    assert civil({"civilStartTime": {"date": {"year": 2026, "month": 11, "day": 2}, "time": {"hours": 6}}}) == "2026-11-02"
    # No civil time: fall back to the physical time shifted by its UTC offset
    assert civil({"startTime": "2026-11-03T02:00:00Z", "startUtcOffset": "-21600s"}) == "2026-11-02"
    assert civil({"civilEndTime": "2026-11-05T07:00:00"}, "End") == "2026-11-05"
    assert civil({}) is None


def test_google_health_distance_needs_a_stated_unit():
    assert google_health._distance_m({"metricsSummary": {"distanceMillimeters": "5000000"}}) == 5000
    assert google_health._distance_m({"distanceMeters": 5000}) == 5000
    assert google_health._distance_m({"distance": 5}) is None        # unit unknown: do not guess


def test_google_health_sync(store, creds):
    _save_token("google_health")
    calls = []

    def handler(request):
        data_type = request.url.path.split("/")[-2]
        calls.append((data_type, request.url.params.get("pageToken")))
        assert request.headers["Authorization"] == "Bearer access-1"
        if data_type == "steps":
            if not request.url.params.get("pageToken"):
                return httpx.Response(200, json={"nextPageToken": "p2", "dataPoints": [
                    {"steps": {"interval": {"civilStartTime": "2026-11-02T08:00:00"}, "count": "4000"}}]})
            return httpx.Response(200, json={"dataPoints": [
                {"steps": {"interval": {"civilStartTime": "2026-11-02T18:00:00"}, "count": "3500"}}]})
        if data_type == "sleep":
            return httpx.Response(200, json={"dataPoints": [
                {"sleep": {"interval": {"civilEndTime": "2026-11-02T06:45:00"}, "summary": {"minutesAsleep": "432"}}}]})
        if data_type == "exercise":
            return httpx.Response(200, json={"dataPoints": [{
                "name": "users/1/dataTypes/exercise/dataPoints/9",
                "exercise": {"exerciseType": "RUNNING", "interval": {
                    "startTime": "2026-11-02T12:30:00Z", "endTime": "2026-11-02T13:00:00Z",
                    "civilStartTime": "2026-11-02T06:30:00"}}}]})
        return httpx.Response(404, json={"error": "unknown type"})   # daily types: not available here

    result = google_health.sync(store, days=30, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert ("steps", "p2") in calls                                   # followed the next page
    assert store.daily("steps") == {"2026-11-02": 7500}
    assert store.daily("sleep_hours") == {"2026-11-02": 7.2}
    run = store.workouts(types=["run"])[0]
    assert run["duration_s"] == 1800 and run["local_date"] == "2026-11-02" and run["distance_m"] is None
    # It says plainly what it could not read, instead of failing or inventing values
    notes = " ".join(result.notes)
    assert "no distance field was recognised" in notes
    assert "daily-resting-heart-rate: skipped" in notes


def test_google_health_403_explains_scopes(store, creds):
    _save_token("google_health")
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(403)))
    with pytest.raises(ConnectorError) as error:
        google_health.sync(store, client=client)
    assert "scope" in str(error.value)


# ---------------------------------------------------------- orangetheory
def _otf_workout():
    metric = lambda value, unit, display=None: SimpleNamespace(metric_value=value, display_unit=unit, display_value=display)  # noqa: E731
    return SimpleNamespace(
        performance_summary_id="ps-1", calories_burned=540, splat_points=17, active_time_seconds=3300,
        heart_rate=SimpleNamespace(avg_hr=148, peak_hr=176),
        zone_time_minutes=SimpleNamespace(gray=2, blue=8, green=28, orange=15, red=2),
        treadmill_data=SimpleNamespace(total_distance=metric(2.4, "mi"), moving_time=metric(None, "", "24:00")),
        otf_class=SimpleNamespace(name="Orange 60", starts_at=datetime(2026, 11, 4, 6, 15),
                                  starts_at_utc=datetime(2026, 11, 4, 12, 15, tzinfo=timezone.utc)),
    )


def test_orangetheory_is_off_by_default(store, monkeypatch):
    monkeypatch.delenv("FITPILOT_ENABLE_ORANGETHEORY", raising=False)
    with pytest.raises(ConnectorError) as error:
        orangetheory.sync(store)
    assert "off by default" in str(error.value)


def test_orangetheory_needs_credentials_in_the_environment(store, monkeypatch):
    monkeypatch.setenv("FITPILOT_ENABLE_ORANGETHEORY", "1")
    monkeypatch.delenv("OTF_EMAIL", raising=False)
    with pytest.raises(ConnectorError) as error:
        orangetheory.sync(store)
    assert "OTF_EMAIL" in str(error.value)


def test_orangetheory_mapping_and_treadmill_mile_time(store):
    from fitpilot.analytics import running

    fake = SimpleNamespace(workouts=SimpleNamespace(get_workouts=lambda start_date, end_date: [_otf_workout()]))
    result = orangetheory.sync(store, days=30, client=fake)
    assert result.workouts == 1 and result.daily_metrics == 1
    workout = store.workouts(types=["orangetheory"])[0]
    assert workout["local_date"] == "2026-11-04" and workout["calories"] == 540 and workout["max_hr"] == 176
    assert workout["extra"]["zone_minutes"]["orange"] == 15
    assert store.daily("splat_points") == {"2026-11-04": 17}
    # 2.4 miles in 24:00 on the treadmill -> 10:00 per mile
    point = running.mile_progress(store, "daily", "2026-11-04", "2026-11-04")["points"][0]
    assert point["avg_mile"] == "10:00"
