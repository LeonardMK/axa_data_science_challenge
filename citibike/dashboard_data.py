"""Prepare compact geographic and time aggregates from Citi Bike Parquet."""

from calendar import monthrange
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl

from .load import TRIP_SCHEMA
from .period import months_ending

BATCH_SIZE = 100_000
GRID_DEGREES = 0.005
CELLS_PER_DEGREE = round(1 / GRID_DEGREES)
GRID_INDEX_TOLERANCE = 1e-10
LATITUDE_BOUNDS = (40.3, 41.1)
LONGITUDE_BOUNDS = (-74.4, -73.5)

DASHBOARD_SCHEMA = {
    "month": pl.String,
    "hour": pl.UInt8,
    "endpoint": pl.String,
    "lat": pl.Float64,
    "lon": pl.Float64,
    "trip_count": pl.UInt64,
    "coordinate_status": pl.String,
    "end_month": pl.String,
    "end_hour": pl.UInt8,
}
AGGREGATE_KEYS = tuple(column for column in DASHBOARD_SCHEMA if column != "trip_count")
TRIP_PROJECTION = (
    "started_at",
    "ended_at",
    "start_lat",
    "start_lng",
    "end_lat",
    "end_lng",
)
PROJECTED_TRIP_SCHEMA = pl.Schema(
    {column: TRIP_SCHEMA[column] for column in TRIP_PROJECTION}
)


def _first_day(month: str) -> date:
    try:
        return date.fromisoformat(f"{month}-01")
    except ValueError as error:
        raise ValueError(
            f"Expected a month in YYYY-MM format, got {month!r}."
        ) from error


def _next_month(first_day: date) -> date:
    days = monthrange(first_day.year, first_day.month)[1]
    try:
        return first_day + timedelta(days=days)
    except OverflowError as error:
        raise ValueError(
            f"{first_day:%Y-%m} has no representable following month."
        ) from error


def _selected_months(start_month: str | None, end_month: str) -> tuple[str, ...]:
    upper_bound = _next_month(_first_day(end_month))
    if start_month is None:
        return months_ending(end_month)
    current = _first_day(start_month)
    if current >= upper_bound:
        raise ValueError("The start month must be on or before the end month.")
    months = []
    while current < upper_bound:
        months.append(current.isoformat()[:7])
        current = _next_month(current)
    return tuple(months)


def _grid_center(coordinate: pl.Expr) -> pl.Expr:
    grid_index = (coordinate * CELLS_PER_DEGREE + GRID_INDEX_TOLERANCE).floor()
    return (grid_index + 0.5) / CELLS_PER_DEGREE


def _endpoint_columns(
    endpoint: str, timestamp: str, months: tuple[str, ...]
) -> tuple[pl.Expr, ...]:
    local_time = pl.col(timestamp)
    month = local_time.str.slice(0, 7)
    lat = pl.col(f"{endpoint}_lat")
    lon = pl.col(f"{endpoint}_lng")
    mappable = lat.is_between(*LATITUDE_BOUNDS, closed="both") & lon.is_between(
        *LONGITUDE_BOUNDS, closed="both"
    )
    status = (
        pl.when(lat.is_null() | lon.is_null())
        .then(pl.lit("missing"))
        .when(mappable)
        .then(pl.lit("mapped"))
        .otherwise(pl.lit("outside"))
    )
    return (
        month.alias(f"{endpoint}_month"),
        month.is_between(pl.lit(months[0]), pl.lit(months[-1]), closed="both").alias(
            f"{endpoint}_selected"
        ),
        local_time.str.slice(11, 2)
        .cast(pl.UInt8, strict=True)
        .alias(f"{endpoint}_hour"),
        pl.when(mappable)
        .then(_grid_center(lat))
        .otherwise(None)
        .alias(f"{endpoint}_grid_lat"),
        pl.when(mappable)
        .then(_grid_center(lon))
        .otherwise(None)
        .alias(f"{endpoint}_grid_lon"),
        status.alias(f"{endpoint}_status"),
    )


def _endpoint_rows(trips: pl.DataFrame, endpoint: str) -> pl.DataFrame:
    return trips.filter(pl.col(f"{endpoint}_selected")).select(
        pl.col(f"{endpoint}_month").alias("month"),
        pl.col(f"{endpoint}_hour").alias("hour"),
        pl.lit(endpoint, dtype=pl.String).alias("endpoint"),
        pl.col(f"{endpoint}_grid_lat").alias("lat"),
        pl.col(f"{endpoint}_grid_lon").alias("lon"),
        pl.col(f"{endpoint}_status").alias("coordinate_status"),
        pl.lit(None, dtype=pl.String).alias("end_month"),
        pl.lit(None, dtype=pl.UInt8).alias("end_hour"),
    )


def _same_cell_rows(trips: pl.DataFrame) -> pl.DataFrame:
    return trips.filter(
        pl.col("start_selected"),
        pl.col("end_selected"),
        pl.col("start_grid_lat") == pl.col("end_grid_lat"),
        pl.col("start_grid_lon") == pl.col("end_grid_lon"),
    ).select(
        pl.col("start_month").alias("month"),
        pl.col("start_hour").alias("hour"),
        pl.lit("same_cell", dtype=pl.String).alias("endpoint"),
        pl.col("start_grid_lat").alias("lat"),
        pl.col("start_grid_lon").alias("lon"),
        pl.col("start_status").alias("coordinate_status"),
        "end_month",
        "end_hour",
    )


def _aggregate_batch(batch: pl.DataFrame, months: tuple[str, ...]) -> pl.DataFrame:
    trips = batch.select(
        *_endpoint_columns("start", "started_at", months),
        *_endpoint_columns("end", "ended_at", months),
    )
    records = pl.concat(
        [
            _endpoint_rows(trips, "start"),
            _endpoint_rows(trips, "end"),
            _same_cell_rows(trips),
        ],
        how="vertical",
        rechunk=False,
    )
    return records.group_by(*AGGREGATE_KEYS).agg(
        pl.len().cast(pl.UInt64).alias("trip_count")
    )


def _window_aggregates(trips: pl.LazyFrame, months: tuple[str, ...]) -> pl.DataFrame:
    lower_bound = pl.lit(_first_day(months[0]).isoformat())
    upper_bound = pl.lit(_next_month(_first_day(months[-1])).isoformat())
    in_window = pl.col("started_at", "ended_at").is_between(
        lower_bound, upper_bound, closed="left"
    )
    selected = trips.filter(pl.any_horizontal(in_window))
    batches = [
        _aggregate_batch(batch, months)
        for batch in selected.collect_batches(
            chunk_size=BATCH_SIZE, maintain_order=False, lazy=False, engine="streaming"
        )
    ]
    if not batches:
        return pl.DataFrame(schema=DASHBOARD_SCHEMA)
    return (
        pl.concat(batches, how="vertical", rechunk=False)
        .group_by(*AGGREGATE_KEYS)
        .agg(pl.col("trip_count").sum())
        .select(*DASHBOARD_SCHEMA)
    )


def _validate_month_coverage(aggregates: pl.DataFrame, months: tuple[str, ...]) -> None:
    available_months = set(aggregates["month"].unique())
    for month in months:
        if month not in available_months:
            raise ValueError(
                f"No trip endpoints in {month}. Import that month or change the requested period."
            )


def _read_aggregates(source: Path, months: tuple[str, ...]) -> pl.DataFrame:
    try:
        trips = pl.scan_parquet(
            source,
            glob=False,
            hive_partitioning=False,
            use_statistics=True,
            cache=False,
        ).select(*TRIP_PROJECTION)
        if trips.collect_schema() != PROJECTED_TRIP_SCHEMA:
            raise ValueError(
                f"Unexpected trip column types in {source}. Run the Citi Bike import first."
            )
        aggregates = _window_aggregates(trips, months)
    except (OSError, pl.exceptions.PolarsError) as error:
        raise ValueError(
            f"Cannot read the Citi Bike trip Parquet file {source}: {error}"
        ) from error
    _validate_month_coverage(aggregates, months)
    return aggregates


def _validate_paths(source: Path, output: Path) -> None:
    if not source.is_file():
        raise FileNotFoundError(
            f"Trip Parquet file not found: {source}. Run the Citi Bike import first."
        )
    if output.exists() and output.samefile(source):
        raise ValueError(
            "The dashboard output must differ from the source Parquet file."
        )


def _publish(aggregates: pl.DataFrame, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".dashboard-build-", dir=output.parent) as temp_dir:
        staged = Path(temp_dir) / output.name
        aggregates.sort(*AGGREGATE_KEYS).write_parquet(
            staged,
            compression="zstd",
            compression_level=3,
            statistics=True,
            row_group_size=BATCH_SIZE,
        )
        staged.replace(output)


def prepare_dashboard_data(
    source: Path,
    output: Path,
    end_month: str,
    start_month: str | None = None,
) -> Path:
    """Write calendar-filtered trip totals and map cells to a Parquet file."""
    _validate_paths(source, output)
    months = _selected_months(start_month, end_month)
    _publish(_read_aggregates(source, months), output)
    return output
