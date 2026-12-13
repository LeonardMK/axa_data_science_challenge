"""Download and publish twelve months of NYC Citi Bike trips."""

import argparse
import fcntl
import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO
from zipfile import BadZipFile

from .download import DownloadedArchive, download_archive
from .load import load_database

DEFAULT_END_MONTH = "2026-11"
MONTH_COUNT = 12
DOWNLOAD_WORKERS = 4


def months_ending(end_month: str) -> tuple[str, ...]:
    """Return the twelve consecutive calendar months ending at end_month."""
    try:
        end = date.fromisoformat(f"{end_month}-01")
    except ValueError as exc:
        raise ValueError("End month must be in YYYY-MM format.") from exc
    last = end.year * 12 + end.month - 1
    if last < 12 + MONTH_COUNT - 1:
        raise ValueError("End month must have eleven preceding calendar months.")
    return tuple(
        f"{month_index // 12:04d}-{month_index % 12 + 1:02d}"
        for month_index in range(last - MONTH_COUNT + 1, last + 1)
    )


def fetch_month(month: str, cache_dir: Path) -> DownloadedArchive:
    logging.info("Checking official archive for %s", month)
    archive = download_archive(month, cache_dir)
    logging.info(
        "Archive ready: %s (%s bytes, SHA-256 %s)",
        archive.url,
        archive.size_bytes,
        archive.sha256,
    )
    return archive


def validate_trip_months(database: Path, months: tuple[str, ...]) -> None:
    with closing(sqlite3.connect(database)) as connection:
        earliest = connection.execute("SELECT min(started_at) FROM trips").fetchone()[0]
        latest = connection.execute("SELECT max(started_at) FROM trips").fetchone()[0]
        if earliest[:7] < months[0] or latest[:7] > months[-1]:
            raise ValueError(
                f"Trip starts span {earliest} to {latest}, outside {months[0]} to {months[-1]}."
            )

        for month in months:
            first_trip = connection.execute(
                "SELECT min(started_at) FROM trips WHERE started_at >= ?", (month,)
            ).fetchone()[0]
            if first_trip is None or first_trip[:7] != month:
                raise ValueError(f"No rides started in the requested month {month}.")


def acquire_import_lock(lock: IO[str], data_dir: Path) -> None:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise RuntimeError(f"An import is already running in {data_dir}.") from exc


def run_import(end_month: str, data_dir: Path) -> Path:
    """Build the database off to the side and publish it only on success."""
    months = months_ending(end_month)
    data_dir.mkdir(parents=True, exist_ok=True)
    database = data_dir / "trips.sqlite"

    with (data_dir / ".trips.lock").open("a") as lock:
        acquire_import_lock(lock, data_dir)
        with TemporaryDirectory(prefix=".trips-build-", dir=data_dir) as build_dir:
            staged = Path(build_dir) / database.name
            fetch = partial(fetch_month, cache_dir=data_dir / "trips")
            executor = ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS)
            try:
                counts = load_database(staged, executor.map(fetch, months))
            finally:
                executor.shutdown(cancel_futures=True)

            if tuple(counts) != months or any(count <= 0 for count in counts.values()):
                raise RuntimeError("The build did not contain all twelve requested months.")
            validate_trip_months(staged, months)
            staged.replace(database)

    for month, count in counts.items():
        logging.info("%s: %s trips", month, count)
    logging.info("Published %s trips to %s", sum(counts.values()), database)
    return database


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--end-month",
        default=DEFAULT_END_MONTH,
        help="last source month in YYYY-MM format (default: %(default)s)",
    )
    parser.add_argument(
        "--data-dir", type=Path, required=True, help="archive cache and database directory"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        run_import(args.end_month, args.data_dir)
    except (OSError, RuntimeError, ValueError, BadZipFile, sqlite3.Error) as exc:
        parser.exit(1, f"Import failed: {exc}\n")


if __name__ == "__main__":
    main()
