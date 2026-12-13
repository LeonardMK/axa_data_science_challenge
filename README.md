# AXA Data Science Challenge

This repository prepares public NYC Citi Bike trips for an analysis of how a bike-sharing operator and an insurer could work together.

## Import trip data

Install Docker with Compose. The first run downloads about 7.2 GB from the [official Citi Bike archive](https://s3.amazonaws.com/tripdata/index.html). Allow additional disk space for the database and indexes.

```bash
python3 -m citibike.download --data-dir data
docker compose run --build --rm ingest
```

The reproducible challenge snapshot covers December 2025 through November 2026. November was the latest published NYC month on December 13, 2026. Pass `--end-month YYYY-MM` to both commands to explicitly request a different twelve-month window.

The download script runs separately. The Compose job uses local ZIP files only and exits with an error if an archive is missing. The job streams every CSV member into `data/trips.sqlite` and reports imported row counts. The download script logs archive sizes and SHA-256 digests. Complete archives are kept under `data/trips/` for subsequent builds. It counts a ride ID once when all thirteen imported trip fields match, preferring the archive for the month the ride started. The job fails on conflicting copies, missing or invalid archives, or trip starts that do not cover the requested calendar months. On success it replaces the previous database atomically.

## Data layout

`trips` contains one row per ride, the thirteen original fields, and the archive month in `source_month`. Station IDs are retained as text, empty station and coordinate values are stored as NULL, and trip timestamps retain the local values supplied by Citi Bike. The database has indexes for ride IDs, start times, and start station plus start time.

Git excludes the contents of `data/`. Future MLflow runs will use a separate metadata database at `data/mlflow/tracking.sqlite` and their own artifact directory. [MLflow documentation](https://mlflow.org/docs/latest/ml/tracking/tutorials/local-database/)

## Tests

Install Python 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/). The fixtures are generated locally. Sync the locked development dependencies and install the Git hooks:

```bash
uv sync --locked
.venv/bin/pre-commit install
.venv/bin/pre-commit run --all-files
```
