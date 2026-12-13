"""Stream Citi Bike trip archives into a SQLite fact table."""

import csv
import io
import sqlite3
import zlib
from collections.abc import Iterable, Iterator
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from zipfile import BadZipFile, ZipFile, ZipInfo

if TYPE_CHECKING:
    from .download import DownloadedArchive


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
REQUIRED_COLUMNS = (0, 1, 2, 3, 12)
COORDINATE_LIMITS = (90, 180, 90, 180)
TripValues = tuple[str | float | None, ...]

CREATE_TRIPS = """
    CREATE TABLE trips (
        ride_id TEXT NOT NULL,
        rideable_type TEXT NOT NULL,
        started_at TEXT NOT NULL,
        ended_at TEXT NOT NULL,
        start_station_name TEXT,
        start_station_id TEXT,
        end_station_name TEXT,
        end_station_id TEXT,
        start_lat REAL,
        start_lng REAL,
        end_lat REAL,
        end_lng REAL,
        member_casual TEXT NOT NULL,
        source_month TEXT NOT NULL
    )
"""
INSERT_TRIP = """
    INSERT INTO trips (
        ride_id, rideable_type, started_at, ended_at,
        start_station_name, start_station_id, end_station_name, end_station_id,
        start_lat, start_lng, end_lat, end_lng, member_casual, source_month
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


def _coordinates(row: list[str]) -> list[float | None]:
    result = []
    for column, limit in zip(range(8, 12), COORDINATE_LIMITS):
        value = row[column]
        if not value:
            result.append(None)
            continue
        try:
            coordinate = float(value)
        except ValueError as error:
            raise ValueError(f"invalid {SOURCE_COLUMNS[column]}: {value!r}") from error
        if not -limit <= coordinate <= limit:
            raise ValueError(f"{SOURCE_COLUMNS[column]} is out of range: {value!r}")
        result.append(coordinate)
    return result


def _validate_required_fields(row: list[str]) -> None:
    for column in REQUIRED_COLUMNS:
        if not row[column].strip():
            raise ValueError(f"empty {SOURCE_COLUMNS[column]}")


def _validate_local_timestamp(value: str, column: str) -> None:
    if len(value) < 19 or value[10] != " ":
        raise ValueError(f"expected a local timestamp in {column}")
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"invalid {column}: {value!r}") from error
    if timestamp.tzinfo is not None:
        raise ValueError(f"unexpected time zone in {column}")


def _trip_values(row: list[str], month: str) -> TripValues:
    if len(row) != len(SOURCE_COLUMNS):
        raise ValueError(f"expected {len(SOURCE_COLUMNS)} columns, got {len(row)}")

    _validate_required_fields(row)
    _validate_local_timestamp(row[2], "started_at")
    _validate_local_timestamp(row[3], "ended_at")
    stations = (value or None for value in row[4:8])
    return (*row[:4], *stations, *_coordinates(row), row[12], month)


def _read_trips(archive: ZipFile, member: ZipInfo, month: str) -> Iterator[TripValues]:
    with archive.open(member) as binary, io.TextIOWrapper(
        binary, encoding="utf-8-sig", newline=""
    ) as stream:
        reader = csv.reader(stream, strict=True)
        try:
            header = next(reader, None)
            if header != list(SOURCE_COLUMNS):
                raise ValueError(f"unexpected CSV header: {header!r}")
            for row in reader:
                yield _trip_values(row, month)
        except (ValueError, csv.Error) as error:
            line = max(reader.line_num, 1)
            raise ValueError(f"{member.filename}, CSV line {line}: {error}") from error


def _load_archive(
    connection: sqlite3.Connection, archive: "DownloadedArchive"
) -> int:
    count = 0
    try:
        with ZipFile(archive.path) as trip_zip:
            for member in trip_zip.infolist():
                if not member.is_dir() and member.filename.lower().endswith(".csv"):
                    with closing(_read_trips(trip_zip, member, archive.month)) as trips:
                        count += connection.executemany(INSERT_TRIP, trips).rowcount
        if count == 0:
            raise ValueError("archive contains no trip rows")
    except (
        BadZipFile, EOFError, zlib.error, NotImplementedError, OSError,
        sqlite3.Error, ValueError,
    ) as error:
        raise ValueError(f"{archive.path.name}: {error}") from error
    return count


def _create_indexes(connection: sqlite3.Connection) -> None:
    try:
        connection.execute("CREATE UNIQUE INDEX trips_ride_id ON trips (ride_id)")
    except sqlite3.IntegrityError as error:
        duplicate = connection.execute(
            """
            SELECT ride_id, group_concat(DISTINCT source_month)
            FROM trips
            GROUP BY ride_id
            HAVING count(*) > 1
            ORDER BY ride_id
            LIMIT 1
            """
        ).fetchone()
        if duplicate is None:
            raise
        ride_id, months = duplicate
        raise ValueError(f"duplicate ride_id {ride_id!r} in {months}") from error
    connection.execute("CREATE INDEX trips_started_at ON trips (started_at)")
    connection.execute("""
        CREATE INDEX trips_start_station_started_at
        ON trips (start_station_id, started_at)
        WHERE start_station_id IS NOT NULL
    """)


def load_database(
    database: Path, archives: Iterable["DownloadedArchive"]
) -> dict[str, int]:
    """Load a fresh database and return the imported row count by archive month."""
    counts = {}
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("BEGIN")
        connection.execute(CREATE_TRIPS)
        for archive in archives:
            if archive.month in counts:
                raise ValueError(f"month {archive.month} was passed to the loader twice")
            counts[archive.month] = _load_archive(connection, archive)
        if not counts:
            raise ValueError("no trip archives were provided")
        _create_indexes(connection)
    return counts
