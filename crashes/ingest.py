"""Build an offline SQLite collision database from a downloaded snapshot."""

import argparse
import csv
import fcntl
import hashlib
import json
import logging
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from citibike.period import DEFAULT_END_MONTH, months_ending

from .schema import (
    COORDINATES,
    COUNTS,
    FIELDS,
    REQUIRED,
    create_table_sql,
)


def _date(value: str) -> str:
    return datetime.fromisoformat(value).date().isoformat()


def _value(field: str, value: str):
    if value == "":
        if field in REQUIRED:
            raise ValueError(f"Missing required field {field}")
        return None
    if field in COUNTS:
        return int(value)
    if field in COORDINATES:
        return float(value)
    return value


def _values(row: list[str], crash_date: str) -> tuple:
    values = tuple(_value(field, value) for field, value in zip(FIELDS, row, strict=True))
    return (crash_date, *values[1:])


def _verify_snapshot(path: Path, end_month: str) -> None:
    manifest = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if manifest["end_month"] != end_month:
        raise ValueError("Snapshot period does not match the requested period")
    if digest != manifest["sha256"] or path.stat().st_size != manifest["bytes"]:
        raise ValueError("Snapshot does not match its download manifest")


def _load_rows(connection: sqlite3.Connection, path: Path, months: tuple[str, ...]) -> Counter:
    counts = Counter()
    placeholders = ", ".join("?" for _ in FIELDS)
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        if tuple(next(reader)) != FIELDS:
            raise ValueError("Unexpected crash CSV header")
        for row in reader:
            try:
                if len(row) != len(FIELDS):
                    raise ValueError(f"Expected {len(FIELDS)} fields, found {len(row)}")
                crash_date = _date(row[0])
                month = crash_date[:7]
                if month not in months:
                    raise ValueError(f"Crash date {crash_date} is outside the requested period")
                connection.execute(f"INSERT INTO crashes VALUES ({placeholders})", _values(row, crash_date))
                counts[month] += 1
            except (ValueError, sqlite3.Error) as error:
                raise ValueError(f"{path.name}, CSV line {reader.line_num}: {error}") from error
    return counts


def build_database(path: Path, snapshot: Path, months: tuple[str, ...]) -> Counter:
    _verify_snapshot(snapshot, months[-1])
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(create_table_sql())
        counts = _load_rows(connection, snapshot, months)
        if any(counts[month] == 0 for month in months):
            raise ValueError("Snapshot does not contain every requested month")
        if connection.execute("SELECT count(*) FROM crashes").fetchone()[0] != sum(counts.values()):
            raise ValueError("Imported row count does not match input")
        connection.execute("CREATE INDEX crashes_date ON crashes (crash_date)")
        if connection.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("SQLite integrity check failed")
    return counts


def run_import(data_dir: Path, end_month: str) -> Path:
    months = months_ending(end_month)
    data_dir.mkdir(parents=True, exist_ok=True)
    database = data_dir / "crashes.sqlite"
    with (data_dir / ".crashes.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with TemporaryDirectory(prefix=".crashes-build-", dir=data_dir) as directory:
            staged = Path(directory) / database.name
            counts = build_database(staged, data_dir / "crashes" / "snapshot.csv", months)
            staged.replace(database)
    logging.info("Imported %s crashes: %s", sum(counts.values()), dict(counts))
    return database


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--end-month", default=DEFAULT_END_MONTH)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    run_import(args.data_dir, args.end_month)


if __name__ == "__main__":
    main()
