"""Import local archives and publish twelve months of NYC Citi Bike trips."""

import argparse
import fcntl
import logging
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import IO
from zipfile import BadZipFile

import polars as pl

from .download import local_archive
from .load import TRIP_SCHEMA, write_trips_parquet
from .period import DEFAULT_END_MONTH, months_ending


def validate_ride_ids(ids: pl.Series, previous: str | None) -> str:
    if ids.null_count() or (ids.str.strip_chars() == "").any():
        raise ValueError("The Parquet file contains a missing ride_id.")
    if previous is not None and ids[0] <= previous:
        raise ValueError("The Parquet file contains duplicate or unsorted ride IDs.")
    if (ids.slice(1) <= ids.slice(0, len(ids) - 1)).any():
        raise ValueError("The Parquet file contains duplicate or unsorted ride IDs.")
    return ids[-1]


def verify_parquet(output: Path, expected: dict[str, int]) -> None:
    logging.info("Verifying Parquet schema, ride IDs and coverage of the requested months")
    trips = pl.scan_parquet(output, glob=False)
    if trips.collect_schema() != TRIP_SCHEMA:
        raise ValueError("The Parquet file has an unexpected trip schema.")
    archive_counts = Counter()
    start_months = set()
    previous_id = None
    for batch in trips.collect_batches(chunk_size=250_000, maintain_order=True, engine="streaming"):
        previous_id = validate_ride_ids(batch["ride_id"], previous_id)
        archive_counts.update(dict(batch.group_by("source_month").len().iter_rows()))
        start_months.update(batch["started_at"].str.slice(0, 7).unique())
    if dict(archive_counts) != expected:
        raise ValueError(f"Unexpected Parquet row counts by source month: {dict(archive_counts)}.")
    if start_months != expected.keys():
        missing = sorted(expected.keys() - start_months)
        outside = sorted(start_months - expected.keys())
        raise ValueError(f"Citi Bike ride-start month coverage differs. Missing: {missing}. Outside: {outside}.")
    logging.info("Verified %s trips in the Parquet file", archive_counts.total())


def acquire_import_lock(lock: IO[str], data_dir: Path) -> None:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise RuntimeError(f"An import is already running in {data_dir}.") from exc


def validate_archive_counts(counts: dict[str, int], months: tuple[str, ...]) -> None:
    if tuple(counts) != months or any(count <= 0 for count in counts.values()):
        raise RuntimeError("The build did not contain all twelve requested months.")


def run_import(end_month: str, data_dir: Path) -> Path:
    """Stage the Parquet file and publish it only after verification."""
    months = months_ending(end_month)
    data_dir.mkdir(parents=True, exist_ok=True)
    output = data_dir / "trips.parquet"

    with (data_dir / ".trips.lock").open("a") as lock:
        acquire_import_lock(lock, data_dir)
        with TemporaryDirectory(prefix=".trips-build-", dir=data_dir) as build_dir:
            staged = Path(build_dir) / output.name
            archives = [local_archive(month, data_dir / "trips") for month in months]
            counts = write_trips_parquet(staged, archives)

            validate_archive_counts(counts, months)
            verify_parquet(staged, counts)
            staged.replace(output)

    for month, count in counts.items():
        logging.info("%s: %s trips", month, count)
    logging.info("Published %s trips to %s", sum(counts.values()), output)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--end-month",
        default=DEFAULT_END_MONTH,
        help="last source month in YYYY-MM format (default: %(default)s)",
    )
    parser.add_argument(
        "--data-dir", type=Path, required=True, help="archive cache and Parquet output directory"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        run_import(args.end_month, args.data_dir)
    except (OSError, RuntimeError, ValueError, BadZipFile, pl.exceptions.PolarsError) as exc:
        parser.exit(1, f"Import failed: {exc}\n")


if __name__ == "__main__":
    main()
