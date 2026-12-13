"""Prepare and summarize NYPD cyclist-involved collisions for the dashboard."""

from pathlib import Path

import polars as pl

from ..crashes.schema import CRASH_SCHEMA, FIELDS
from .data import map_coordinate_columns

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
OUTCOME_FIELDS = ("number_of_persons_injured", "number_of_persons_killed")
CELL_KEYS = ("lat", "lon")


def load_crashes(path: Path) -> pl.DataFrame:
    return _load_fields(path, CRASH_FIELDS)


def load_insurance_crashes(path: Path) -> pl.DataFrame:
    crashes = _load_fields(path, (*CRASH_FIELDS, *OUTCOME_FIELDS))
    if any(crashes.select(*OUTCOME_FIELDS).null_count().row(0)):
        raise ValueError("Missing NYPD injury or fatality counts.")
    return crashes


def _load_fields(path: Path, fields: tuple[str, ...]) -> pl.DataFrame:
    try:
        crashes = pl.read_parquet(
            path,
            columns=fields,
            glob=False,
            hive_partitioning=False,
            use_pyarrow=False,
        )
    except (OSError, pl.exceptions.PolarsError) as error:
        raise ValueError(
            f"Cannot read collision data {path}. Run the NYPD import first."
        ) from error
    if crashes.schema != pl.Schema({field: CRASH_SCHEMA[field] for field in fields}):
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
    measures = []
    if set(OUTCOME_FIELDS).issubset(crashes.columns):
        measures = [
            pl.col(OUTCOME_FIELDS[0]).alias("injuries"),
            pl.col(OUTCOME_FIELDS[1]).alias("fatalities"),
            pl.sum_horizontal(
                [
                    pl.col(field).fill_null("").str.strip_chars().ne("").cast(pl.UInt8)
                    for field in VEHICLE_FIELDS
                ]
            ).alias("vehicles"),
        ]
    return (
        dated.filter(pl.col("month").is_in(months) & bicycle_type)
        .unique(subset="collision_id", keep="first", maintain_order=True)
        .select(
            *measures,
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


def crash_cells(crashes: pl.DataFrame) -> pl.DataFrame:
    return (
        crashes.filter(pl.col("coordinate_status") == "mapped")
        .group_by(*CELL_KEYS)
        .agg(pl.col(*CRASH_MEASURES).sum())
        .sort(*CELL_KEYS)
    )
