# AXA Data Science Challenge

This repository prepares public NYC Citi Bike trips for an analysis of how a bike-sharing operator and an insurer could work together.

## Import trip data

Create a Python 3.13 virtual environment and install the pinned runtime dependency from the repository root. The download command retrieves about 7.2 GB from the [official Citi Bike archive](https://s3.amazonaws.com/tripdata/index.html). Allow additional disk space for the database and indexes.

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m citibike.download --data-dir data
.venv/bin/python -m citibike.ingest --data-dir data
```

The reproducible challenge snapshot covers December 2025 through November 2026. November was the latest published NYC month on December 13, 2026. Pass `--end-month YYYY-MM` to both commands to explicitly request a different twelve-month window.

The download script runs separately. The import command uses local ZIP files only and exits with an error if an archive is missing. The import validates and deduplicates trips with Polars, orders the result by ride ID, loads `data/trips.sqlite`, and reports its progress and row counts. The download script logs archive sizes and SHA-256 digests. Complete archives are kept under `data/trips/` for subsequent builds. It counts a ride ID once when the trip fields match within a latitude tolerance of 0.000000000001 degrees and equivalent numeric station IDs, preferring the archive for the month the ride started. The job fails on conflicting copies, missing or invalid archives, or trip starts that do not cover the requested calendar months. The job retains trips starting outside the requested calendar months. Filter by local start time when analyzing the period. On success it replaces the previous database atomically.

## Data layout

`trips` contains one row per ride, the thirteen original fields, and the archive month in `source_month`. Station IDs are retained as text, empty station and coordinate values are stored as NULL, and trip timestamps retain the local values supplied by Citi Bike. The ride ID is the primary key. Secondary indexes cover start time and start station plus start time.

Git excludes the contents of `data/`. Future MLflow runs will use a separate metadata database at `data/mlflow/tracking.sqlite` and their own artifact directory. [MLflow documentation](https://mlflow.org/docs/latest/ml/tracking/tutorials/local-database/)

## Tests

Install the development dependencies and run the tests with Python 3.13. The fixtures are generated locally.

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```
