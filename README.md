# AXA Data Science Challenge

This repository prepares public NYC Citi Bike trips for an analysis of how a bike-sharing operator and an insurer could work together.

## Import trip data

Install Python 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/), then run these commands from the repository root. The download command retrieves about 7.2 GB from the [official Citi Bike archive](https://s3.amazonaws.com/tripdata/index.html). Allow additional disk space for the temporary build files and the final Parquet file.

```bash
uv run --locked --no-dev python -m citibike.download --data-dir data
uv run --locked --no-dev python -m citibike.ingest --data-dir data
```

The reproducible challenge snapshot covers December 2025 through November 2026. November was the latest published NYC month on December 13, 2026. Pass `--end-month YYYY-MM` to both commands to explicitly request a different twelve-month window.

The download command keeps the source ZIP files under `data/trips/` and logs their sizes and SHA-256 digests. The import command uses those files offline and fails if an archive is missing or invalid. It logs its progress and counts, validates the source rows, and uses Polars to write `data/trips.parquet`, sorted by ride ID.

The import compares station IDs numerically only when two rows share a ride ID and allows latitude differences up to 0.000000000001 degrees. It keeps one row for equivalent copies, preferring the archive for the month the ride started. Conflicting copies stop the build. Trips starting outside the requested months are retained. Filter by local start time when analyzing the period.

Before publishing, the import reads the staged Parquet back in batches and verifies the schema, nonempty and unique ride IDs, row counts per archive, and coverage of the requested start months. It replaces the output atomically after these checks pass.

## Data layout

`data/trips.parquet` contains one row per ride, the thirteen original fields, and the archive month in `source_month`. Station IDs are retained as text, empty station and coordinate values are stored as null, and trip timestamps retain the local values supplied by Citi Bike. The import enforces `ride_id` as the unique record key.

Git excludes the contents of `data/`.

## Tests

Sync the locked development dependencies into `.venv`, the path used by the Git hooks. Then install the hooks and run the same quality checks as CI. Test fixtures are generated locally.

```bash
UV_PROJECT_ENVIRONMENT=.venv uv sync --locked
.venv/bin/pre-commit install
.venv/bin/pre-commit run --all-files
```

## Import NYPD collision data

Download the NYC Open Data snapshot for the same twelve-month window as the Citi Bike trips, then build the Parquet file offline. Reuse an existing snapshot by running only the import command.

```bash
.venv/bin/python -m crashes.download --data-dir data
.venv/bin/python -m crashes.ingest --data-dir data
```

Both commands default to December 2025 through November 2026. To use another window, pass the same `--end-month YYYY-MM` to the Citi Bike and collision commands. The download requests all collision types in the selected window and stores the CSV and its manifest under `data/crashes/`. The manifest records the source URL, retrieval time, end month, byte count, SHA-256 digest, and row count.

The offline import verifies the manifest, the 29 source fields, unique collision IDs, required values, and monthly coverage. `crash_date` is a date, coordinates are floating point, injury and fatality counts are integers, and the remaining fields are text. The date, time, collision ID, and eight injury and fatality counts are required. The other 18 fields retain their source nulls. The importer reads the staged Parquet back and checks the schema and data before atomically replacing `data/crashes.parquet`.

Read `data/trips.parquet` and `data/crashes.parquet` together with Polars. For a comparison by ride start and collision date, apply the same analysis window to both files. The trip file can contain rides starting before the window, and the datasets have no shared event identifier.
