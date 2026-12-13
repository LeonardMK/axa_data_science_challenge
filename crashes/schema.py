"""Source fields and SQLite storage types for collision events."""

SOURCE_COLUMNS = (
    "CRASH DATE", "CRASH TIME", "BOROUGH", "ZIP CODE", "LATITUDE", "LONGITUDE",
    "LOCATION", "ON STREET NAME", "CROSS STREET NAME", "OFF STREET NAME",
    "NUMBER OF PERSONS INJURED", "NUMBER OF PERSONS KILLED",
    "NUMBER OF PEDESTRIANS INJURED", "NUMBER OF PEDESTRIANS KILLED",
    "NUMBER OF CYCLIST INJURED", "NUMBER OF CYCLIST KILLED",
    "NUMBER OF MOTORIST INJURED", "NUMBER OF MOTORIST KILLED",
    "CONTRIBUTING FACTOR VEHICLE 1", "CONTRIBUTING FACTOR VEHICLE 2",
    "CONTRIBUTING FACTOR VEHICLE 3", "CONTRIBUTING FACTOR VEHICLE 4",
    "CONTRIBUTING FACTOR VEHICLE 5", "COLLISION_ID", "VEHICLE TYPE CODE 1",
    "VEHICLE TYPE CODE 2", "VEHICLE TYPE CODE 3", "VEHICLE TYPE CODE 4",
    "VEHICLE TYPE CODE 5",
)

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


def create_table_sql() -> str:
    columns = []
    for name in FIELDS:
        kind = "INTEGER" if name in COUNTS else "REAL" if name in COORDINATES else "TEXT"
        required = " NOT NULL" if name in REQUIRED else ""
        primary = " PRIMARY KEY" if name == "collision_id" else ""
        columns.append(f'"{name}" {kind}{required}{primary}')
    return f"CREATE TABLE crashes ({', '.join(columns)}) STRICT"
