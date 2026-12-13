"""Schema shared by trip import and dashboard preparation."""

import polars as pl

SOURCE_COLUMNS = (
    "ride_id",
    "rideable_type",
    "started_at",
    "ended_at",
    "start_station_name",
    "start_station_id",
    "end_station_name",
    "end_station_id",
    "start_lat",
    "start_lng",
    "end_lat",
    "end_lng",
    "member_casual",
)
TRIP_SCHEMA = pl.Schema({
    column: pl.Float64 if column in SOURCE_COLUMNS[8:12] else pl.String
    for column in (*SOURCE_COLUMNS, "source_month")
})
