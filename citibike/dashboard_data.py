"""Prepare compact geographic and time aggregates from the trip database."""

import sqlite3
from calendar import monthrange
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl

from .period import months_ending

BATCH_SIZE = 100_000
GRID_DEGREES = 0.005
CELLS_PER_DEGREE = round(1 / GRID_DEGREES)
GRID_INDEX_TOLERANCE = 1e-10
LATITUDE_BOUNDS = (40.3, 41.1)
LONGITUDE_BOUNDS = (-74.4, -73.5)
ENDPOINT_KEYS = ("hour", "endpoint", "lat", "lon")

DASHBOARD_SCHEMA = {
    "month": pl.String,
    "hour": pl.UInt8,
    "endpoint": pl.String,
    "lat": pl.Float64,
    "lon": pl.Float64,
    "trip_count": pl.UInt64,
}
TRIP_PROJECTION = {
    "started_at": pl.String,
    "start_lat": pl.Float64,
    "start_lng": pl.Float64,
    "end_lat": pl.Float64,
    "end_lng": pl.Float64,
}
MONTH_TRIPS = """
    SELECT started_at, start_lat, start_lng, end_lat, end_lng
    FROM trips
    WHERE started_at >= ? AND started_at < ?
"""


def _first_day(month: str) -> date:
    try:
        return date.fromisoformat(f"{month}-01")
    except ValueError as error:
        raise ValueError(f"Expected a month in YYYY-MM format, got {month!r}.") from error


def _next_month(first_day: date) -> date:
    days = monthrange(first_day.year, first_day.month)[1]
    try:
        return first_day + timedelta(days=days)
    except OverflowError as error:
        raise ValueError(f"{first_day:%Y-%m} has no representable following month.") from error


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


def _endpoints(trips: pl.DataFrame, endpoint: str) -> pl.DataFrame:
    lat = pl.col(f"{endpoint}_lat")
    lon = pl.col(f"{endpoint}_lng")
    mappable = lat.is_between(*LATITUDE_BOUNDS, closed="both") & lon.is_between(
        *LONGITUDE_BOUNDS, closed="both"
    )
    return trips.select(
        "hour",
        pl.lit(endpoint, dtype=pl.String).alias("endpoint"),
        pl.when(mappable).then(_grid_center(lat)).otherwise(None).alias("lat"),
        pl.when(mappable).then(_grid_center(lon)).otherwise(None).alias("lon"),
    )


def _aggregate_batch(rows: list[tuple]) -> pl.DataFrame:
    trips = pl.DataFrame(rows, schema=TRIP_PROJECTION, orient="row", strict=True)
    trips = trips.with_columns(
        pl.col("started_at").str.slice(11, 2).cast(pl.UInt8, strict=True).alias("hour")
    )
    endpoints = pl.concat(
        [_endpoints(trips, "start"), _endpoints(trips, "end")],
        how="vertical",
        rechunk=False,
    )
    return endpoints.group_by(*ENDPOINT_KEYS).agg(pl.len().cast(pl.UInt64).alias("trip_count"))


def _month_aggregates(connection: sqlite3.Connection, month: str) -> pl.DataFrame:
    first_day = _first_day(month)
    lower_bound = first_day.isoformat()
    upper_bound = _next_month(first_day).isoformat()
    with closing(connection.execute(MONTH_TRIPS, (lower_bound, upper_bound))) as trips:
        batches = []
        while rows := trips.fetchmany(BATCH_SIZE):
            batches.append(_aggregate_batch(rows))
    if not batches:
        raise ValueError(
            f"No trips started in {month}. Import that month or change the requested period."
        )
    return (
        pl.concat(batches, how="vertical", rechunk=False)
        .group_by(*ENDPOINT_KEYS)
        .agg(pl.col("trip_count").sum())
        .with_columns(pl.lit(month, dtype=pl.String).alias("month"))
        .select(*DASHBOARD_SCHEMA)
    )


def _read_aggregates(database: Path, months: tuple[str, ...]) -> pl.DataFrame:
    uri = f"{database.resolve().as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)) as source:
            source.execute("BEGIN")
            monthly = [_month_aggregates(source, month) for month in months]
    except sqlite3.Error as error:
        raise ValueError(f"Cannot read the PR #4 trip schema from {database}: {error}") from error
    return pl.concat(monthly, how="vertical", rechunk=True)


def _validate_paths(database: Path, output: Path) -> None:
    if not database.is_file():
        raise FileNotFoundError(f"Trip database not found: {database}. Run the Citi Bike import first.")
    if output.exists() and output.samefile(database):
        raise ValueError("The dashboard output must differ from the source database.")


def _publish(aggregates: pl.DataFrame, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".dashboard-build-", dir=output.parent) as temp_dir:
        staged = Path(temp_dir) / output.name
        aggregates.sort("month", *ENDPOINT_KEYS).write_parquet(
            staged, compression="zstd", compression_level=3, statistics=True, row_group_size=BATCH_SIZE
        )
        staged.replace(output)


def prepare_dashboard_data(
    database: Path,
    output: Path,
    end_month: str,
    start_month: str | None = None,
) -> Path:
    """Write calendar-filtered trip totals and map cells to a Parquet file."""
    _validate_paths(database, output)
    months = _selected_months(start_month, end_month)
    _publish(_read_aggregates(database, months), output)
    return output
