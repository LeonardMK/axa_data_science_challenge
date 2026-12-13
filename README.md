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

Open [the local dashboard](http://127.0.0.1:8050). The browser needs internet access to load the CARTO basemap. The dashboard reads the prepared Parquet file at startup. Run `prepare` again and restart `serve` after changing the SQLite data or the analysis period. If the import exits before publishing a database, check its error before running `prepare`.

The default window covers December 2025 through November 2026. Override `--end-month YYYY-MM` to use the twelve months through a different end month. Pass both `--start-month YYYY-MM` and `--end-month YYYY-MM` for an explicit inclusive window. Use complete calendar months for daily comparison. Preparation reads SQLite without modifying it and requires at least one trip start in every requested month.

Month, season and hour filters apply together to trip starts in New York local time, including when the map displays arrivals. Seasons are December–February, March–May, June–August and September–November. Hourly profiles show trips per selected calendar day in each season. Monthly bars use the number of calendar days in each month, so totals from months of different lengths are comparable. The trip count shows the absolute volume selected by all filters.

The map groups endpoint coordinates into fixed 0.005° cells. Larger circles indicate more trips per selected calendar day on a common scale across filters. Hover over a cell to see its daily rate and absolute count. The mapped and unmapped totals refer to the displayed endpoint. Trips with missing coordinates or coordinates outside the greater New York extent still contribute to the trip total and time charts. The map shows where rides began or ended and supports analysis of trip volumes.

## Tests

Install the development tools into the same environment and run the test suite. The fixtures are generated locally.

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
