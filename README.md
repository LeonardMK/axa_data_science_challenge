# AXA Data Science Challenge

This repository prepares public NYC Citi Bike trips for an analysis of how a bike-sharing operator and an insurer could work together.

## Import trip data

Create a Python 3.13 virtual environment and install the pinned runtime dependency from the repository root. The download command retrieves about 7.2 GB from the [official Citi Bike archive](https://s3.amazonaws.com/tripdata/index.html). Allow additional disk space for the temporary build files and the final Parquet file.

```bash
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m citibike.download --data-dir data
.venv/bin/python -m citibike.ingest --data-dir data
```

The reproducible challenge snapshot covers December 2025 through November 2026. November was the latest published NYC month on December 13, 2026. Pass `--end-month YYYY-MM` to both commands to explicitly request a different twelve-month window.

The download command keeps the source ZIP files under `data/trips/` and logs their sizes and SHA-256 digests. The import command uses those files offline and fails if an archive is missing or invalid. It logs its progress and counts, validates the source rows, and uses Polars to write `data/trips.parquet`, sorted by ride ID.

The import compares station IDs numerically only when two rows share a ride ID and allows latitude differences up to 0.000000000001 degrees. It keeps one row for equivalent copies, preferring the archive for the month the ride started. Conflicting copies stop the build. Trips starting outside the requested months are retained. Filter by local start time when analyzing the period.

Before publishing, the import reads the staged Parquet back in batches and verifies the schema, nonempty and unique ride IDs, row counts per archive, and coverage of the requested start months. It replaces the output atomically after these checks pass.

## Data layout

`data/trips.parquet` contains one row per ride, the thirteen original fields, and the archive month in `source_month`. Station IDs are retained as text, empty station and coordinate values are stored as null, and trip timestamps retain the local values supplied by Citi Bike. The import enforces `ride_id` as the unique record key.

Git excludes the contents of `data/`.

## Tests

Install the development dependencies and run the tests with Python 3.13. The fixtures are generated locally.

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```
