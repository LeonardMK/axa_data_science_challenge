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

## Tests

Run the import tests with Python 3.13. The fixtures are generated locally.

```bash
python3 -m unittest discover -s tests -v
```

## Import NYPD collision data

Download the official crash snapshot for the selected twelve-month window and then build the database offline:

```bash
python3 -m crashes.download --data-dir data
python3 -m crashes.ingest --data-dir data
```

The default window is December 2025 through November 2026; pass the same `--end-month YYYY-MM` to both commands to select another twelve-month period. All collision types in the window are included. The download requests only that window from NYPD and replaces the cached snapshot with a fresh export and records the source URL, retrieval time, size, and SHA-256 in `data/crashes/snapshot.json`. The offline import checks the snapshot against this manifest, retains source values including NULLs, checks monthly coverage and SQLite integrity, and atomically publishes `data/crashes.sqlite` only after a successful build. `collision_id` is the primary key. `crash_date`, `crash_time`, `collision_id`, and all eight injury and fatality counts are required; the remaining fields accept NULL, based on the observed challenge-period source snapshot. Missing required values or duplicate IDs stop publication. The snapshot can change when NYPD revises reports; download again before rebuilding to include corrections.

The `crashes` table contains one row per reported collision and all 29 fields. Dates use ISO text, coordinates use REAL, counts use INTEGER, and the remaining source fields use TEXT. The LOCATION value is kept as source text. Attach `crashes.sqlite` to a connection to `trips.sqlite` to query both datasets. Neither dataset identifies which collision involved a particular Citi Bike ride.
