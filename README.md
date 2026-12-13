# AXA Data Science Challenge

This repository prepares public NYC Citi Bike trips for an analysis of how a bike-sharing operator and an insurer could work together.

## Project structure

Run the challenge from the repository root. The code lives in `src/`, where the trip and crash modules build the source Parquet datasets and the app prepares dashboard data and serves the explorer. The operating reports module exports the separately collected monthly reports. `src/main.py` is the dashboard entry point. uv installs the dependencies for the checkout.

## Import trip data

Install Python 3.13 and [uv](https://docs.astral.sh/uv/getting-started/installation/), then run these commands from the repository root. The download command retrieves about 7.2 GB from the [official Citi Bike archive](https://s3.amazonaws.com/tripdata/index.html). Allow additional disk space for the temporary build files and the final Parquet file.

```bash
uv run python -m src.trips.download --data-dir data
uv run python -m src.trips.ingest --data-dir data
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
uv run python -m src.operating_reports --data-dir data
```

The export writes `data/operating_reports/monthly_operating_metrics.parquet`. It requires one row per report month and retains the CSV columns and values, including the source PDF, page numbers, and reported zeroes. Counts, distance in miles, and page numbers are stored as integers. The export validates the staged Parquet against the CSV before publishing it.

## Explore insurance scenarios

The [six work packages and acceptance criteria](PLAN.md) cover a fictional annual membership add-on. With all three Parquet files ready, use the normal dashboard command below. The app looks for `operating_reports/monthly_operating_metrics.parquet` beside the dashboard file. Use `serve --reports PATH` to specify another location. Missing automatic reports preserve the original explorer. Explicitly requested reports must exist. Supplied reports must cover the same twelve months as the dashboard.

- **Portfolio Overview** separates operator totals from trip-start data. Member trips divided by the average monthly membership stock approximate annual usage. These counts cannot identify unique members. Explorer filters affect only the map and its associated charts and counts.
- **Risk Analysis** divides documented reports by reported trips. It applies the outcome shares of unique NYPD bicycle collisions to the annual report count. The local comparison uses mapped cells with any trip start over the full year, without weighting by volume. Start cells approximate activity, with no route data. Fatalities take precedence over injuries. The last two descriptive indicators overlap the four pricing categories. A marginal Wilson interval for each share, multiplied by the fixed report count, assumes independent events with a common probability. It cannot account for selection, reporting or transfer bias. Police data may omit solo crashes.
- **Insurance Simulator** uses documentation by Citi Bike as the starting point. NYPD inclusion does not determine coverage. Relative usage, relative per-trip risk and reporting uplift multiply the expected reports per policy. The baseline assumes equal reporting rates across riders. In each category, the share times the assumed payout probability times mean combined payment contributes to expected cost per report. The initial 50% probabilities, payment amounts, prices and costs are examples only. Neither dataset identifies actual liability, insured claims, repair costs or payments.

The premium view labels estimates and assumptions, itemizes the price and ranks sensitivity by price range. Basic assumptions cover administration, loading, commission and margin. Advanced assumptions cover cost allocation, usage, risk, reporting and category payments. Adoption only changes unit pricing through fixed costs. With no fixed costs, a unit price can be calculated before enrollment. The collapsible portfolio section contains the retail price, which only affects portfolio outcomes.

At the proposed price, annual result equals expected policies times net contribution per policy less fixed costs. Net contribution deducts commission, expected loss and administration. The required price adds risk loading on expected loss and allocated fixed costs to loss and administration, then divides by one minus commission and target margin. Rates use decimal fractions in the formula. Figures are displayed rounded. Operating break-even uses the smallest positive whole policy count covering fixed costs for positive contribution. Sensitivities vary one input at a time by 20% in both directions. These scenarios do not constitute an insurance quote.

## Explore trip activity

If `data/dashboard.parquet` and `data/crashes.parquet` are ready, start the dashboard from the repository root.

```bash
uv run python -m src.main
```

Open the dashboard in your browser. The browser needs internet access to load the CARTO basemap. [Local dashboard](http://127.0.0.1:8050)

After importing trip data, build or refresh the trip aggregates with the following command.

```bash
uv run python -m src.main prepare --trips data/trips.parquet --output data/dashboard.parquet
```

At startup, the dashboard reads the prepared Parquet file once with Polars. The Dash callback closes over that DataFrame and keeps the aggregates in server memory. Changing a filter reaggregates the matching rows in memory and sends the updated figures and summary metrics to the browser. Each server process loads its own copy. Run `prepare` again after rebuilding the trip Parquet file or changing the analysis period, then restart the dashboard to load the new aggregates.

The default window covers May 2025 through April 2026. Override `--end-month YYYY-MM` to use the twelve months through a different end month. Pass both `--start-month YYYY-MM` and `--end-month YYYY-MM` for an explicit inclusive window. Preparation reads the start timestamp and coordinates from the trip Parquet file and requires at least one trip start in every requested month. Existing dashboard aggregates with separate endpoint data can still be served using their start records.

An empty month selection includes all covered months. Each trip is counted by its start month and hour in New York local time. For example, 18:00–19:00 includes trips starting at or after 18:00 and before 19:00. A trip from 17:59 to 18:30 counts in the 17:00–18:00 window. The headline, hourly chart, and monthly chart show trip counts for the selected filters.

The map counts each trip in its 0.005° start cell. Its colors show trips in the cell, trips per selected calendar day, or share of all mapped trips. Color scales stay fixed across filter changes. Hover shows each cell's actual values, including values above the color scale's upper limit.

Trips with missing start coordinates or start coordinates outside the fixed NYC map bounds contribute to the total and time charts. The map legend reports both reasons, and the relative color scale uses the total of mapped trips as its denominator.

### Cyclist-involved crashes

The collision file must cover all displayed dashboard months. A collision counts once when any of its five vehicle fields matches an approved bicycle or e-bike label. Matching uses the full label after trimming it and ignoring case. Pedicabs do not qualify as bicycles. A collision involving a pedicab and an E-Bike qualifies through the E-Bike.

Crashes use the same 0.005° × 0.005° grid as trip starts. Points on grid lines go to the cell to the north or east. Each crash marker summarizes its cell and sits at its center.

The map and time charts use the selected months and hours in New York local time. Hover over a crash marker to see crash counts and cyclist injuries and fatalities for its cell. The time charts include crashes without valid map coordinates, and the map status reports how many of those crashes it omits.

The NYPD totals cover reported crashes involving qualifying bicycles across the city. Citi Bike trip starts provide context about bike-share activity. The data sources cannot establish a Citi Bike crash rate.

## Tests

Sync the development dependencies into `.venv`, the path used by the Git hooks. Then install the hooks and run the same quality checks as CI. Test fixtures are generated locally.

```bash
UV_PROJECT_ENVIRONMENT=.venv uv sync
.venv/bin/pre-commit install
.venv/bin/pre-commit run --all-files
```

## Import NYPD collision data

Download the NYC Open Data snapshot for the same twelve-month window as the Citi Bike trips, then build the Parquet file offline. Reuse an existing snapshot by running only the import command.

```bash
uv run python -m src.crashes.download --data-dir data
uv run python -m src.crashes.ingest --data-dir data
```

Both commands default to May 2025 through April 2026. To use another window, pass the same `--end-month YYYY-MM` to the Citi Bike and collision commands. The download requests all collision types in the selected window and stores the CSV and its manifest under `data/crashes/`. The manifest records the source URL, retrieval time, end month, byte count, SHA-256 digest, and row count.

The offline import verifies the manifest, the 29 source fields, unique collision IDs, required values, and monthly coverage. `crash_date` is a date, coordinates are floating point, injury and fatality counts are integers, and the remaining fields are text. The date, time, collision ID, and eight injury and fatality counts are required. The other 18 fields retain their source nulls. The importer reads the staged Parquet back and checks the schema and data before atomically replacing `data/crashes.parquet`.

The default trip and NYPD outputs cover May 1, 2025 at 00:00 inclusive through May 1, 2026 at 00:00 exclusive in New York local time. Trips are selected by ride start and collisions by crash date. The Citi Bike operating-report Parquet covers the same twelve report months. These datasets have no shared event identifier.

### Statistical intervals

Risk Analysis uses the 95% Poisson score interval for the report rate at fixed exposure. The projected outcome intervals separately use Wilson limits with the observed report count fixed.

The required annual price uses an approximate 95% log-delta interval. For each of the four mutually exclusive categories, let w be payout probability times mean payment and p its NYPD share. With M = sum(p w), K reports and n police collisions, the estimated log loss variance is 1/K + sum(p (w − M)²)/(n M²). This combines Poisson counts with multinomial shares, accounting for the constraint that shares sum to one. Multiply loaded loss by exp(±1.96 times the square root of that variance), then apply unchanged expenses, commission and margin. The interval is unavailable at zero reports, zero mean payment or zero enrollment with positive fixed costs.

This approximation assumes independent samples, fixed exposure and stable reporting. Overlap between sources, sparse events, clustering and changes in reporting can affect coverage. It excludes uncertainty in scenario settings and in transferring police outcomes. The interval describes a modeled mean price, not next year's realized losses.
