"""Stream Citi Bike trip archives into a SQLite fact table."""

import csv
import io
import logging
import math
import sqlite3
import zlib
from collections import Counter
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


def _matching_trip_fields(first: sqlite3.Row, second: sqlite3.Row) -> bool:
    return all(
        _matching_coordinate(first[field], second[field])
        if field in ("start_lat", "end_lat")
        else _matching_station_id(first[field], second[field])
        if field in ("start_station_id", "end_station_id")
        else first[field] == second[field]
        for field in SOURCE_COLUMNS
    )


def _matching_station_id(first: str | None, second: str | None) -> bool:
    if first == second:
        return True
    try:
        left, right = float(first), float(second)
    except (ValueError, TypeError):
        return False
    return math.isfinite(left) and left == right


def _matching_coordinate(first: float | None, second: float | None) -> bool:
    if first is None or second is None:
        return first == second
    return abs(first - second) <= 1e-12


def _validated_duplicate_rows(connection: sqlite3.Connection, ride_id: str) -> list[sqlite3.Row]:
    cursor = connection.cursor()
    cursor.row_factory = sqlite3.Row
    primary, *duplicates = cursor.execute(
        """
        SELECT rowid AS duplicate_rowid, * FROM trips WHERE ride_id = ?
        ORDER BY source_month = substr(started_at, 1, 7) DESC, rowid
        """,
        (ride_id,),
    ).fetchall()
    months = {row["source_month"] for row in (primary, *duplicates)}
    if any(not _matching_trip_fields(primary, duplicate) for duplicate in duplicates):
        raise ValueError(f"conflicting duplicate ride_id {ride_id!r} in {', '.join(sorted(months))}")
    if len(months) > 1 and primary["started_at"][:7] not in months:
        raise ValueError(f"duplicate ride_id {ride_id!r} is absent from its start-month archive")
    return duplicates


def _remove_exact_duplicates(connection: sqlite3.Connection) -> Counter[str]:
    connection.execute("CREATE INDEX trips_ride_id_lookup ON trips (ride_id)")
    connection.execute("""
        CREATE TEMP TABLE duplicate_ride_ids AS
        SELECT ride_id FROM trips GROUP BY ride_id HAVING count(*) > 1
    """)
    removed = Counter()
    for (ride_id,) in connection.execute("SELECT ride_id FROM duplicate_ride_ids ORDER BY ride_id"):
        duplicates = _validated_duplicate_rows(connection, ride_id)
        connection.executemany(
            "DELETE FROM trips WHERE rowid = ?", ((row["duplicate_rowid"],) for row in duplicates)
        )
        removed.update(row["source_month"] for row in duplicates)
    connection.execute("DROP TABLE temp.duplicate_ride_ids")
    connection.execute("DROP INDEX trips_ride_id_lookup")
    return removed


def _publish_primary_key_table(connection: sqlite3.Connection) -> None:
    connection.execute("ALTER TABLE trips RENAME TO staged_trips")
    connection.execute(CREATE_TRIPS.replace("ride_id TEXT NOT NULL", "ride_id TEXT NOT NULL PRIMARY KEY"))
    connection.execute("INSERT INTO trips SELECT * FROM staged_trips")
    connection.execute("DROP TABLE staged_trips")


def _validate_loaded_rows(connection: sqlite3.Connection, expected: int) -> None:
    actual = connection.execute("SELECT count(*) FROM trips").fetchone()[0]
    if actual != expected:
        raise ValueError(f"Expected {expected} trips after deduplication, found {actual}")
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")


def _create_indexes(connection: sqlite3.Connection) -> None:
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
        input_rows = sum(counts.values())
        removed = _remove_exact_duplicates(connection)
        for month, count in removed.items():
            counts[month] -= count
        logging.info("Collapsed %s matching duplicate rows", removed.total())
        _publish_primary_key_table(connection)
        _create_indexes(connection)
        _validate_loaded_rows(connection, input_rows - removed.total())
        logging.info("Reconciled %s input rows to %s published trips", input_rows, sum(counts.values()))
    return counts
