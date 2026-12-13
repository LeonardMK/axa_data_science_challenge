"""Stream Citi Bike trip archives into a SQLite fact table."""

import csv
import logging
import math
import sqlite3
from collections import Counter
from collections.abc import Iterable
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from zipfile import BadZipFile, ZipFile, ZipInfo

import polars as pl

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


def _validate_trip_values(row: list[str]) -> None:
    _validate_required_fields(row)
    _validate_local_timestamp(row[2], "started_at")
    _validate_local_timestamp(row[3], "ended_at")


def _matching_trip_fields(first: dict, second: dict) -> bool:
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


def _invalid_required_fields() -> pl.Expr:
    invalid = pl.lit(False)
    for index in REQUIRED_COLUMNS:
        column = pl.col(SOURCE_COLUMNS[index])
        invalid = invalid | column.is_null() | (column.str.strip_chars() == "")
    return invalid


def _invalid_timestamps() -> pl.Expr:
    invalid = pl.lit(False)
    for column in ("started_at", "ended_at"):
        value = pl.col(column)
        invalid = invalid | value.str.strptime(pl.Datetime, format="%Y-%m-%d %H:%M:%S%.f", strict=False).is_null() | ~value.str.contains(
            r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(\.\d+)?$"
        )
    return invalid


def _invalid_coordinates() -> pl.Expr:
    invalid = pl.lit(False)
    for column, limit in zip(SOURCE_COLUMNS[8:12], COORDINATE_LIMITS):
        value = pl.col(column)
        number = value.cast(pl.Float64, strict=False)
        invalid = invalid | (value.is_not_null() & (number.is_null() | ~number.is_between(-limit, limit)))
    return invalid


def _raise_invalid_trip(bad: pl.DataFrame, member: str) -> None:
    raw = [value if value is not None else "" for value in bad.select(SOURCE_COLUMNS).row(0)]
    try:
        _validate_trip_values(raw)
    except ValueError as error:
        raise ValueError(f"{member}, CSV line {bad['line'][0]}: {error}") from error
    raise ValueError(f"{member}, CSV line {bad['line'][0]}: invalid trip")


def _validate_frame(frame: pl.DataFrame, member: str) -> pl.DataFrame:
    if frame.columns != list(SOURCE_COLUMNS):
        raise ValueError(f"{member}: unexpected CSV header: {frame.columns!r}")
    invalid = _invalid_required_fields() | _invalid_timestamps() | _invalid_coordinates()
    bad = frame.with_row_index("line", offset=2).filter(invalid).head(1)
    if bad.height:
        _raise_invalid_trip(bad, member)
    return frame.with_columns(pl.col(SOURCE_COLUMNS[8:12]).cast(pl.Float64))


def _partition_member(archive: ZipFile, member: ZipInfo, month: str, folder: Path, part: int) -> int:
    try:
        with archive.open(member) as stream:
            frame = pl.read_csv(stream, infer_schema=False, raise_if_empty=False)
        frame = _validate_frame(frame, member.filename)
        if frame.is_empty():
            return 0
        frame = frame.with_row_index("source_row").with_columns(
            pl.lit(month).alias("source_month"),
            pl.lit(part).alias("source_part"),
            pl.col("ride_id").str.slice(0, 1).alias("prefix"),
        )
        for (prefix,), group in frame.partition_by("prefix", as_dict=True, maintain_order=True).items():
            path = folder / prefix.encode("utf-8").hex()
            path.mkdir(exist_ok=True)
            group.drop("prefix").write_parquet(path / f"{part:04d}.parquet")
        return frame.height
    except (pl.exceptions.PolarsError, csv.Error, OSError, BadZipFile) as error:
        raise ValueError(f"{member.filename}: {error}") from error


def _partition_archive(archive: "DownloadedArchive", folder: Path, part: int) -> tuple[int, int]:
    logging.info("Reading archive %s", archive.path.name)
    count = 0
    with ZipFile(archive.path) as source:
        for member in source.infolist():
            if not member.is_dir() and member.filename.lower().endswith(".csv"):
                logging.info("Validating %s", member.filename)
                count += _partition_member(source, member, archive.month, folder, part)
                part += 1
    if not count:
        raise ValueError(f"{archive.path.name}: archive contains no trip rows")
    logging.info("Validated %s rows in %s", count, archive.path.name)
    return count, part


def _partition_archives(archives: Iterable["DownloadedArchive"], folder: Path) -> dict[str, int]:
    counts = {}
    part = 0
    for archive in archives:
        if archive.month in counts:
            raise ValueError(f"month {archive.month} was passed to the loader twice")
        counts[archive.month], part = _partition_archive(archive, folder, part)
    if not counts:
        raise ValueError("no trip archives were provided")
    return counts


def _check_duplicate(group: pl.DataFrame) -> list[dict]:
    rows = group.to_dicts()
    primary, *duplicates = rows
    months = {row["source_month"] for row in rows}
    if any(not _matching_trip_fields(primary, row) for row in duplicates):
        raise ValueError(f"conflicting duplicate ride_id {primary['ride_id']!r} in {', '.join(sorted(months))}")
    if len(months) > 1 and primary["started_at"][:7] not in months:
        raise ValueError(f"duplicate ride_id {primary['ride_id']!r} is absent from its start-month archive")
    return duplicates


def _clean_partition(folder: Path, counts: dict[str, int], result: Path) -> int:
    frame = pl.scan_parquet(str(folder / "*.parquet")).with_columns(
        (pl.col("source_month") == pl.col("started_at").str.slice(0, 7)).alias("preferred")
    ).sort(["ride_id", "preferred", "source_part", "source_row"], descending=[False, True, False, False]).collect(engine="streaming")
    duplicate_rows = frame.filter(pl.col("ride_id").is_duplicated())
    removed = Counter()
    for group in duplicate_rows.partition_by("ride_id", maintain_order=True):
        removed.update(row["source_month"] for row in _check_duplicate(group))
    for month, count in removed.items():
        counts[month] -= count
    cleaned = frame.unique(subset=["ride_id"], keep="first", maintain_order=True)
    cleaned.select(*SOURCE_COLUMNS, "source_month").write_parquet(result)
    return sum(removed.values())


def _clean_partitions(folder: Path, counts: dict[str, int]) -> list[Path]:
    output = []
    removed = 0
    for index, partition in enumerate(sorted(folder.iterdir())):
        result = folder.parent / f"clean-{index:04d}.parquet"
        logging.info("Checking duplicate rides in partition %s", partition.name)
        removed += _clean_partition(partition, counts, result)
        output.append(result)
    logging.info("Validated and removed %s duplicate rows", removed)
    return output


def _write_sqlite(database: Path, paths: list[Path], counts: dict[str, int]) -> None:
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("BEGIN")
        connection.execute(CREATE_TRIPS.replace("ride_id TEXT NOT NULL", "ride_id TEXT NOT NULL PRIMARY KEY"))
        for index, path in enumerate(paths):
            logging.info("Loading sorted partition %s of %s into SQLite", index + 1, len(paths))
            frame = pl.read_parquet(path)
            connection.executemany(INSERT_TRIP, frame.iter_rows())
        logging.info("Creating dashboard indexes")
        connection.execute("CREATE INDEX trips_started_at ON trips (started_at)")
        connection.execute("""
            CREATE INDEX trips_start_station_started_at
            ON trips (start_station_id, started_at)
            WHERE start_station_id IS NOT NULL
        """)
        logging.info("Verifying SQLite row count and integrity")
        actual = connection.execute("SELECT count(*) FROM trips").fetchone()[0]
        if actual != sum(counts.values()):
            raise ValueError(f"Expected {sum(counts.values())} trips after deduplication, found {actual}")
        if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")


def load_database(database: Path, archives: Iterable["DownloadedArchive"]) -> dict[str, int]:
    """Validate and deduplicate trips with Polars before loading SQLite."""
    with TemporaryDirectory(prefix="polars-", dir=database.parent) as temp:
        folder = Path(temp) / "partitions"
        folder.mkdir()
        counts = _partition_archives(archives, folder)
        logging.info("Validated %s input trips", sum(counts.values()))
        cleaned = _clean_partitions(folder, counts)
        _write_sqlite(database, cleaned, counts)
    return counts
