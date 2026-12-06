# FitPilot

An MCP server that pulls your health and fitness data from every app you use into one local store, then answers the questions those apps answer separately: how your mile time is moving, what your current and estimated max is on each lift, where to focus next, and how sleep and stress line up with performance. It also writes a PDF progress report you can download.

Everything runs on your machine. Data sits in one SQLite file under `~/.fitpilot`. The only network calls are the ones a sync connector makes to its own service.

## What it does

| You ask | Tool | You get |
|---|---|---|
| "How long does a mile take me, and is it improving?" | `mile_time_progress` | Average and best mile per day / week / month / year, trend, chart |
| "What's my current max?" | `current_max` | Heaviest load actually lifted per lift, all-time and last 90 days |
| "Help me work out my max" | `estimate_max` | Estimated 1RM (Epley + Brzycki), confidence, loads to train at, a safe test protocol |
| "Where should I focus?" | `focus_recommendations` | Ranked focus areas with the numbers behind each and example workouts |
| "Is poor sleep or stress hurting me?" | `recovery_impact` | Correlation of sleep, stress, HRV and resting HR with performance, with a scatter chart |
| "Show my progress" | `get_summary`, `progress_chart`, `strength_progress` | Roll-ups and charts by day, week, month or year |
| "Give me a report" | `generate_report`, `export_data` | PDF progress report; raw data as CSV or JSON |

Also: `list_sources`, `import_file`, `sync_source`, `log_strength_set`, `log_run`, `log_daily_metric`, `load_demo_data`, `clear_source`.

## Data sources

How data gets in depends on what each company allows. Status checked December 2026.

| Source | How FitPilot gets the data | Kind | Tested |
|---|---|---|---|
| **Apple Health** | Health app > profile > *Export All Health Data* (`export.zip`). Apple has no cloud API or web portal for Health data. | file | Parser tested on generated export files |
| **Samsung Health** | Samsung Health > Settings > *Download personal data* (CSV folder). No cloud API; on-phone access needs an Android app using Health Connect or the Samsung Health Data SDK. | file | Parser tested on generated files; column layout is undocumented, so matching is tolerant |
| **Google Health (Fitbit, Pixel Watch)** | Google Health API, OAuth sign-in. | api | **Experimental**: written from Google's reference, not yet run against a live account |
| **Fitbit** | Same as Google Health. The Fitbit Web API was switched off on 30 October 2026. | api | see above |
| **Strava** | Official API v3, OAuth sign-in. Also bridges Garmin, Polar, Coros, Wahoo, Zwift and Peloton via their auto-upload to Strava. | api | Mapping tested with mocked responses |
| **Orangetheory** | No public API. Uses the open-source [`otf-api`](https://pypi.org/project/otf-api/) client, which signs in to the member app's backend with your own login. | portal (opt-in) | Mapping tested with stand-in objects, not a live account |
| **CrossFit: SugarWOD** | *Export Workouts* CSV. Barbell lifts become strength sets, WODs become benchmarks. | file | Tested on files with SugarWOD's published column names |
| **CrossFit: Beyond the Whiteboard** | Results CSV export, stored as benchmarks. | file | Tested |
| **Anything else** | `strength_csv`, `runs_csv`, `daily_csv`: any spreadsheet export (Strong, Hevy, Google Takeout tables, your own log) with column auto-detection and an optional column mapping. Or log by hand with the `log_*` tools. | file | Tested |

### The three kinds of connector

- **file**: you export from the app, FitPilot reads the file. No credentials. Re-importing is safe.
- **api**: an official API with OAuth. One-time browser sign-in (`fitpilot auth <source>`); tokens are kept in `~/.fitpilot/tokens.json`, owner-readable only.
- **portal**: the service has no public API, so the connector signs in to the app's own backend as you. These are **unofficial, off by default and read-only**. They can break when the app changes, and automated access may not be permitted by the service's terms, so turning one on is your call for your own account. FitPilot never works around CAPTCHAs or bot detection.

Where there is no portal to sign in to at all (Apple Health, Samsung Health), the only routes are the export file or a phone-side companion app. See the roadmap.

## Install

Requires Python 3.11+.

```bash
git clone https://github.com/smanish83/FitPilot.git
cd FitPilot
pip install -e .                      # add ".[orangetheory]" for the Orangetheory connector
fitpilot demo                         # optional: one year of synthetic data to try it
fitpilot report                       # writes a PDF to ~/.fitpilot/reports
```

### Connect it to an MCP client

Claude Desktop (`claude_desktop_config.json`), or any client that launches stdio servers:

```json
{
  "mcpServers": {
    "fitpilot": {
      "command": "fitpilot",
      "env": {
        "FITPILOT_UNITS": "imperial"
      }
    }
  }
}
```

Then ask things like *"Import my Apple Health export from ~/Downloads/export.zip"*, *"How has my mile time changed this year?"*, *"What's my estimated squat max?"*, *"Where should I focus this month?"*, *"Make my 2026 report."*

### Command line

```bash
fitpilot sources                                  # what is connected
fitpilot import apple_health ~/Downloads/export.zip
fitpilot import sugarwod ~/Downloads/workouts.csv --unit lb
fitpilot auth strava && fitpilot sync strava --days 90
fitpilot report --year 2026
fitpilot export --format csv
fitpilot clear demo
```

## Setting up the online sources

Copy `.env.example` and fill in what you use. Never commit `.env`.

**Google Health (Fitbit / Pixel Watch).** Create a Google Cloud project, enable the Google Health API, and create an OAuth client of type *Web application* with redirect URI `http://127.0.0.1:8765/callback`. Google classes every Google Health scope as Restricted, so expect to add yourself as a test user on the consent screen. Set `GOOGLE_HEALTH_CLIENT_ID` and `GOOGLE_HEALTH_CLIENT_SECRET`, then `fitpilot auth google_health`. FitPilot requests read-only scopes for activity, sleep and health metrics.

**Strava.** Create an API application at strava.com/settings/api with callback domain `127.0.0.1`. Set `STRAVA_CLIENT_ID` and `STRAVA_CLIENT_SECRET`, then `fitpilot auth strava`.

**Orangetheory.** `pip install -e ".[orangetheory]"`, set `FITPILOT_ENABLE_ORANGETHEORY=1`, `OTF_EMAIL` and `OTF_PASSWORD`. Read the note on portal connectors above first.

## How the numbers are worked out

- **Mile time** is run duration divided by miles run, for runs of at least one mile. It is average pace over the run, not a timed all-out mile unless the run was one. Orangetheory treadmill blocks count when distance and time are available.
- **Current max** is the heaviest load you actually lifted. **Estimated 1RM** is the mean of the Epley and Brzycki formulas for sets of 2 to 10 reps (Epley only for 11 to 12; sets above 12 reps are not used). The two are always reported separately.
- **Focus areas** compare your last four weeks with the four before and with common public-health reference points (150 minutes of aerobic activity and two strength days a week, seven hours of sleep). Each one shows the numbers it came from.
- **Recovery impact** scores each training day against your own median over the previous six weeks, then correlates that with last night's sleep, that day's HRV and resting heart rate, and the previous day's stress. The trailing baseline removes the long-term fitness trend. These are associations in your own data, not proof of cause, and the output flags when there are too few days to say anything.
- **Two sources, same day.** Daily metrics take one value per day from the preferred source (set `FITPILOT_SOURCE_PRIORITY`, otherwise the source with the most history). A workout that arrives from two sources (same type, starts within ten minutes) is counted once.

FitPilot gives general fitness information from your own logged data. It is not medical advice.

## Privacy

Health data is sensitive. FitPilot keeps it in one local SQLite file, sends nothing to any server of its own, and has no telemetry. `.gitignore` excludes databases, tokens, `.env` and export files so they cannot be committed by accident. Delete `~/.fitpilot` to remove everything.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Layout: `connectors/` (one module per source, all writing through `store.py`), `analytics/` (pure functions over the store), `charts.py` and `visuals.py` (PNG charts), `report.py` (PDF and exports), `server.py` (MCP tools), `cli.py`.

To add a source, write a module with `INFO` and either `import_path(store, path)` or `sync(store, days)`, and register it in `connectors/__init__.py`. Nothing else changes.

## Roadmap

- Confirm the Google Health mapping against a live account (exercise distance, daily resting HR and HRV).
- Android companion app that reads Health Connect and pushes to FitPilot, so Samsung Health syncs without manual exports.
- iOS route for automatic Apple Health sync.
- Portal connectors for CrossFit apps (SugarWOD, Wodify), built against real account pages.
- Garmin, Oura and Whoop connectors.

## License

MIT
