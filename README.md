# AXA Data Science Challenge

This repository prepares public NYC Citi Bike trips for an analysis of how a bike-sharing operator and an insurer could work together.

## Project structure

The Python package lives under `src/axa_data_science_challenge/`. The `trips` and `crashes` subpackages build the source Parquet datasets. The `app` subpackage prepares the dashboard data and serves the explorer. `operating_reports.py` exports the separately collected monthly reports. Run the package with `python -m axa_data_science_challenge` to see the dashboard commands.

## Import trip data

Install Python 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/), then run these commands from the repository root. The download command retrieves about 7.2 GB from the [official Citi Bike archive](https://s3.amazonaws.com/tripdata/index.html). Allow additional disk space for the temporary build files and the final Parquet file.

```bash
uv run --locked --no-dev python -m axa_data_science_challenge.trips.download --data-dir data
uv run --locked --no-dev python -m axa_data_science_challenge.trips.ingest --data-dir data
```

The default challenge window covers May 2025 through April 2026 in New York local time. Pass `--end-month YYYY-MM` to both commands to explicitly request a different twelve-month window.

The download command keeps the source ZIP files under `data/trips/` and logs their sizes and SHA-256 digests. The import command uses those files offline and fails if an archive is missing or invalid. It logs its progress and counts, validates the source rows, and uses Polars to write `data/trips.parquet`, sorted by ride ID.

The import compares station IDs numerically only when two rows share a ride ID and allows latitude differences up to 0.000000000001 degrees. It keeps one row for equivalent copies, preferring the archive for the month the ride started. Conflicting copies stop the build. The output retains rides that start within the requested months. A ride starting before the end of April and ending in May belongs to April.

Before publishing, the import reads the staged Parquet back in batches and verifies the schema, nonempty and unique ride IDs, row counts per archive, and coverage of the requested start months. It replaces the output atomically after these checks pass.

## Data layout

`data/trips.parquet` contains one row per ride, the thirteen original fields, and the archive month in `source_month`. Station IDs are retained as text, empty station and coordinate values are stored as null, and trip timestamps retain the local values supplied by Citi Bike. The import enforces `ride_id` as the unique record key.

Git excludes the contents of `data/`.

## Export Citi Bike monthly operating reports

Place the CSV extracted from the May 2025 through April 2026 reports at `data/operating_reports/monthly_operating_metrics.csv`. Run the following command from the repository root.

```bash
uv run --locked --no-dev python -m axa_data_science_challenge.operating_reports --data-dir data
```

The export writes `data/operating_reports/monthly_operating_metrics.parquet`. It requires one row per report month and retains the CSV columns and values, including the source PDF, page numbers, and reported zeroes. Counts, distance in miles, and page numbers are stored as integers. The export validates the staged Parquet against the CSV before publishing it.

## Explore trip activity

Once the trip import has published `data/trips.parquet`, prepare the dashboard aggregates and start the app from the repository root.

```bash
uv run --locked --no-dev python -m axa_data_science_challenge prepare --trips data/trips.parquet --output data/dashboard.parquet
uv run --locked --no-dev --extra dashboard python -m axa_data_science_challenge serve --data data/dashboard.parquet
```

Open the dashboard in your browser. The browser needs internet access to load the CARTO basemap. [Local dashboard](http://127.0.0.1:8050)

At startup, `serve` reads the prepared Parquet file once with Polars. The Dash callback closes over that DataFrame and keeps the aggregates in server memory. Changing a filter reaggregates the matching rows in memory and sends the updated figures and summary metrics to the browser. Each server process loads its own copy. Run `prepare` again after rebuilding the trip Parquet file or changing the analysis period, then restart `serve` to load the new aggregates.

The default window covers May 2025 through April 2026. Override `--end-month YYYY-MM` to use the twelve months through a different end month. Pass both `--start-month YYYY-MM` and `--end-month YYYY-MM` for an explicit inclusive window. Preparation reads the start timestamp and coordinates from the trip Parquet file and requires at least one trip start in every requested month. Existing dashboard aggregates with separate endpoint data can still be served using their start records.

An empty month selection includes all covered months. Each trip is counted by its start month and hour in New York local time. For example, 18:00–19:00 includes trips starting at or after 18:00 and before 19:00. A trip from 17:59 to 18:30 counts in the 17:00–18:00 window. The headline, hourly chart, and monthly chart show trip counts for the selected filters.

The map counts each trip in its 0.005° start cell. Its colors show trips in the cell, trips per selected calendar day, or share of all mapped trips. Color scales stay fixed across filter changes. Hover shows each cell's actual values, including values above the color scale's upper limit.

Trips with missing start coordinates or start coordinates outside the fixed NYC map bounds contribute to the total and time charts. The map legend reports both reasons, and the relative color scale uses the total of mapped trips as its denominator.

### Add cyclist-involved crashes

After the NYPD import, start the dashboard with both datasets.

```bash
uv run --locked --no-dev --extra dashboard python -m axa_data_science_challenge serve --data data/dashboard.parquet --crashes data/crashes.parquet
```

The collision file must cover all displayed dashboard months. A collision counts once when any of its five vehicle fields matches an approved bicycle or e-bike label. Matching uses the full label after trimming it and ignoring case. Pedicabs do not qualify as bicycles. A collision involving a pedicab and an E-Bike qualifies through the E-Bike.

Crashes use the same 0.005° × 0.005° grid as trip starts. Points on grid lines go to the cell to the north or east. Each crash marker summarizes its cell and sits at its center.

The time charts compare trip starts with reported crash times in New York local time. Both use the selected months and hours. Toggle the crash markers on the map and select a marker or trip cell to see the crash count and the sums of cyclists injured and killed in that cell. Clearing the selection restores totals for all locations, including crashes without valid map coordinates. The map status reports the number omitted for their coordinates.

The NYPD totals cover reported crashes involving qualifying bicycles across the city. Citi Bike trip starts provide context about bike-share activity. The data sources cannot establish a Citi Bike crash rate.

## Tests

Sync the locked development dependencies into `.venv`, the path used by the Git hooks. Then install the hooks and run the same quality checks as CI. Test fixtures are generated locally.

```bash
UV_PROJECT_ENVIRONMENT=.venv uv sync --locked --extra dashboard
.venv/bin/pre-commit install
.venv/bin/pre-commit run --all-files
```

## Import NYPD collision data

Download the NYC Open Data snapshot for the same twelve-month window as the Citi Bike trips, then build the Parquet file offline. Reuse an existing snapshot by running only the import command.

```bash
uv run --locked --no-dev python -m axa_data_science_challenge.crashes.download --data-dir data
uv run --locked --no-dev python -m axa_data_science_challenge.crashes.ingest --data-dir data
```

Both commands default to May 2025 through April 2026. To use another window, pass the same `--end-month YYYY-MM` to the Citi Bike and collision commands. The download requests all collision types in the selected window and stores the CSV and its manifest under `data/crashes/`. The manifest records the source URL, retrieval time, end month, byte count, SHA-256 digest, and row count.

The offline import verifies the manifest, the 29 source fields, unique collision IDs, required values, and monthly coverage. `crash_date` is a date, coordinates are floating point, injury and fatality counts are integers, and the remaining fields are text. The date, time, collision ID, and eight injury and fatality counts are required. The other 18 fields retain their source nulls. The importer reads the staged Parquet back and checks the schema and data before atomically replacing `data/crashes.parquet`.

The default trip and NYPD outputs cover May 1, 2025 at 00:00 inclusive through May 1, 2026 at 00:00 exclusive in New York local time. Trips are selected by ride start and collisions by crash date. The Citi Bike operating-report Parquet covers the same twelve report months. These datasets have no shared event identifier.
