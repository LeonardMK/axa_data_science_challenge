"""Source fields and Parquet types for collision events."""

import polars as pl

FIELDS = (
    "crash_date", "crash_time", "borough", "zip_code", "latitude", "longitude",
    "location", "on_street_name", "off_street_name", "cross_street_name",
    "number_of_persons_injured", "number_of_persons_killed",
    "number_of_pedestrians_injured", "number_of_pedestrians_killed",
    "number_of_cyclist_injured", "number_of_cyclist_killed",
    "number_of_motorist_injured", "number_of_motorist_killed",
    "contributing_factor_vehicle_1", "contributing_factor_vehicle_2",
    "contributing_factor_vehicle_3", "contributing_factor_vehicle_4",
    "contributing_factor_vehicle_5", "collision_id", "vehicle_type_code1",
    "vehicle_type_code2", "vehicle_type_code_3", "vehicle_type_code_4",
    "vehicle_type_code_5",
)

REQUIRED = frozenset(("crash_date", "crash_time", "collision_id", *FIELDS[10:18]))
COUNTS = frozenset(FIELDS[10:18])
COORDINATES = frozenset(("latitude", "longitude"))


def _field_type(name: str) -> pl.DataType:
    if name == "crash_date":
        return pl.Date()
    if name in COUNTS:
        return pl.Int64()
    if name in COORDINATES:
        return pl.Float64()
    return pl.String()


CRASH_SCHEMA = pl.Schema({field: _field_type(field) for field in FIELDS})
