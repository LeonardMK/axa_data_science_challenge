"""Prepare and summarize NYPD cyclist-involved collisions for the dashboard."""

from pathlib import Path

import polars as pl

from crashes.schema import CRASH_SCHEMA, FIELDS

from .dashboard_data import map_coordinate_columns

BICYCLE_TYPES = (
    "bicycle",
    "bicyclist",
    "bike",
    "e-bike",
    "e-bike (must have pedals)",
    "e bike",
    "ebike",
    "electric bike",
)
VEHICLE_FIELDS = FIELDS[24:]
CRASH_MEASURES = ("crash_count", "cyclists_injured", "cyclists_killed")
CRASH_LABELS = ("Cyclist-involved crashes", "Cyclists injured", "Cyclists killed")
CRASH_FIELDS = (
    "collision_id",
    "crash_date",
    "crash_time",
    "latitude",
    "longitude",
    "number_of_cyclist_injured",
    "number_of_cyclist_killed",
    *VEHICLE_FIELDS,
)
CRASH_COLOR = "#a64025"
CELL_KEYS = ("lat", "lon")


def load_crashes(path: Path) -> pl.DataFrame:
    try:
        crashes = pl.read_parquet(
            path,
            columns=CRASH_FIELDS,
            glob=False,
            hive_partitioning=False,
            use_pyarrow=False,
        )
    except (OSError, pl.exceptions.PolarsError) as error:
        raise ValueError(
            f"Cannot read collision data {path}. Run the NYPD import first."
        ) from error
    if crashes.schema != pl.Schema(
        {field: CRASH_SCHEMA[field] for field in CRASH_FIELDS}
    ):
        raise ValueError(
            f"Unexpected collision column types in {path}. Run the NYPD import first."
        )
    return crashes


def prepare_crashes(crashes: pl.DataFrame, months: list[str]) -> pl.DataFrame:
    dated = crashes.with_columns(
        pl.col("crash_date").dt.to_string("%Y-%m").alias("month")
    )
    missing = sorted(set(months) - set(dated["month"].unique()))
    if missing:
        raise ValueError(
            f"Collision data is missing dashboard months: {', '.join(missing)}."
        )
    bicycle_type = pl.any_horizontal(
        pl.col(field).str.strip_chars().str.to_lowercase().is_in(BICYCLE_TYPES)
        for field in VEHICLE_FIELDS
    )
    return (
        dated.filter(pl.col("month").is_in(months) & bicycle_type)
        .unique(subset="collision_id", keep="first", maintain_order=True)
        .select(
            "month",
            pl.col("crash_time")
            .str.strip_chars()
            .str.to_time(format="%H:%M", strict=True)
            .dt.hour()
            .cast(pl.UInt8)
            .alias("hour"),
            *map_coordinate_columns("latitude", "longitude"),
            pl.lit(1, dtype=pl.UInt64).alias("crash_count"),
            pl.col("number_of_cyclist_injured").alias("cyclists_injured"),
            pl.col("number_of_cyclist_killed").alias("cyclists_killed"),
        )
    )


def crash_totals(crashes: pl.DataFrame) -> tuple[str, str, str]:
    counts = crashes.select(pl.col(*CRASH_MEASURES).sum()).row(0)
    return tuple(f"{count:,}" for count in counts)


def crash_cells(crashes: pl.DataFrame) -> pl.DataFrame:
    return (
        crashes.filter(pl.col("coordinate_status") == "mapped")
        .group_by(*CELL_KEYS)
        .agg(pl.col(*CRASH_MEASURES).sum())
        .sort(*CELL_KEYS)
    )
