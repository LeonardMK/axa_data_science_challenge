# AXA Data Science Challenge

This repository prepares public NYC Citi Bike trips for an analysis of how a bike-sharing operator and an insurer could work together.

## Import trip data

Use Python 3.13 from the repository root. The download command retrieves about 7.2 GB from the [official Citi Bike archive](https://s3.amazonaws.com/tripdata/index.html). Allow additional disk space for the database and indexes.

```bash
python3 -m citibike.download --data-dir data
python3 -m citibike.ingest --data-dir data
```

The reproducible challenge snapshot covers December 2025 through November 2026. November was the latest published NYC month on December 13, 2026. Pass `--end-month YYYY-MM` to both commands to explicitly request a different twelve-month window.

The download script runs separately. The import command uses local ZIP files only and exits with an error if an archive is missing. The job streams every CSV member into `data/trips.sqlite` and reports imported row counts. The download script logs archive sizes and SHA-256 digests. Complete archives are kept under `data/trips/` for subsequent builds. It counts a ride ID once when the trip fields match within a latitude tolerance of 0.000000000001 degrees, preferring the archive for the month the ride started. The job fails on conflicting copies, missing or invalid archives, or trip starts that do not cover the requested calendar months. The job retains trips starting outside the requested calendar months. Filter by local start time when analyzing the period. On success it replaces the previous database atomically.

## Data layout

`trips` contains one row per ride, the thirteen original fields, and the archive month in `source_month`. Station IDs are retained as text, empty station and coordinate values are stored as NULL, and trip timestamps retain the local values supplied by Citi Bike. The ride ID is the primary key. Secondary indexes cover start time and start station plus start time.

Git excludes the contents of `data/`. Future MLflow runs will use a separate metadata database at `data/mlflow/tracking.sqlite` and their own artifact directory. [MLflow documentation](https://mlflow.org/docs/latest/ml/tracking/tutorials/local-database/)

## Explore trip activity

Create a Python 3.13 environment from the repository root and install the dashboard dependencies.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dashboard.txt
```

Once the import has published `data/trips.sqlite`, prepare the dashboard data and start the app.

```bash
.venv/bin/python -m citibike.dashboard_cli prepare --database data/trips.sqlite --output data/dashboard.parquet
.venv/bin/python -m citibike.dashboard_cli serve --data data/dashboard.parquet
```

Open the dashboard in your browser. The browser needs internet access to load the CARTO basemap. If the import exits before publishing a database, check its error before running `prepare`. [Local dashboard](http://127.0.0.1:8050)

At startup, `serve` reads the prepared Parquet file once with Polars. The Dash callback closes over that DataFrame and keeps the aggregates in server memory. Changing a filter reaggregates the matching rows in memory and sends the updated figures and summary metrics to the browser. Each server process loads its own copy. Run `prepare` again after changing the SQLite data or analysis period, then restart `serve` to load the new aggregates.

The default window covers December 2025 through November 2026. Override `--end-month YYYY-MM` to use the twelve months through a different end month. Pass both `--start-month YYYY-MM` and `--end-month YYYY-MM` for an explicit inclusive window. Use complete calendar months for daily comparison. Preparation reads SQLite without modifying it and requires at least one trip endpoint in every requested month. It includes starts and ends that fall inside the requested window, even when the ride crosses a window boundary.

Rebuild older dashboard Parquet files with `prepare` before serving. The current schema stores independent start and end aggregates and same-cell ride counts by both endpoints' times.

An empty month selection includes all covered months. Each start and end is filtered by its own month and hour in New York local time. For example, 18:00–19:00 includes points from 18:00 up to 19:00, excluding 19:00 itself. The default 00:00–24:00 includes every hour. A ride that starts at 17:59 and ends at 18:30 contributes only its end to an 18:00–19:00 selection. The hourly chart shows starts and ends per calendar day across the selected months. The monthly chart divides each month's selected starts and ends by the number of calendar days in that month.

The shared map groups selected, mapped endpoints into fixed 0.005° cells. A ride counts once in each cell containing a selected endpoint. When both points are selected and fall in the same cell, the ride counts once there. A ride with selected points in two different cells counts in both. The map colors cells by rides in the cell, rides per selected calendar day, or share of all mapped ride-cell counts. Color scales stay fixed across filter changes. Hover shows each cell's actual values, including values above the color scale's upper limit.

The overview counts start and end points separately. Points with missing coordinates or coordinates outside the fixed NYC map bounds still contribute to total and unmapped points and to the time charts. They are excluded from the map and its share denominator. The map reports missing starts and ends and separately reports points outside its bounds when present. Zoom does not change the bounds used to determine whether a point is mapped. A ride's other endpoint can still appear when its location and time match the map selection.

## Tests

Install the development tools into the same environment and run the test suite. The fixtures are generated locally.

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
