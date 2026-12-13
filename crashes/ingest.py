"""Build a Parquet collision fact table from a downloaded snapshot offline."""

import argparse
import csv
import hashlib
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl

from citibike.ingest import acquire_import_lock
from citibike.period import DEFAULT_END_MONTH, months_ending

from .schema import COORDINATES, COUNTS, CRASH_SCHEMA, FIELDS, REQUIRED


def _verify_snapshot(path: Path, end_month: str) -> int:
    manifest = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    if manifest["end_month"] != end_month:
        raise ValueError("Snapshot period does not match the requested period")
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != manifest["sha256"] or path.stat().st_size != manifest["bytes"]:
        raise ValueError("Snapshot does not match its download manifest")
    return manifest["rows"]


def _snapshot_rows(path: Path) -> Iterator[tuple[str | None, ...]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        if tuple(next(reader, ())) != FIELDS:
            raise ValueError("Unexpected crash CSV header")
        for row in reader:
            if len(row) != len(FIELDS):
                raise ValueError(f"{path.name}, CSV line {reader.line_num}: expected {len(FIELDS)} fields")
            yield tuple(value or None for value in row)


def _read_snapshot(path: Path) -> pl.DataFrame:
    return pl.DataFrame(
        list(_snapshot_rows(path)), schema={field: pl.String for field in FIELDS}, orient="row", strict=True
    )


def _cast_fields(crashes: pl.DataFrame) -> pl.DataFrame:
    return crashes.with_columns(
        pl.col("crash_date").str.strptime(
            pl.Datetime("us"), format="%Y-%m-%dT%H:%M:%S%.f", strict=True, exact=True
        ).dt.date(),
        pl.col(sorted(COUNTS)).str.strip_chars().cast(pl.Int64, strict=True),
        pl.col(sorted(COORDINATES)).str.strip_chars().cast(pl.Float64, strict=True),
    )


def _validate_required_fields(crashes: pl.DataFrame) -> None:
    for field in sorted(REQUIRED):
        column = crashes[field]
        if column.null_count() or (column.dtype == pl.String and (column.str.strip_chars() == "").any()):
            raise ValueError(f"Missing required field {field}")


def _monthly_counts(crashes: pl.DataFrame) -> dict[str, int]:
    months = crashes.select(pl.col("crash_date").dt.to_string("%Y-%m").alias("month"))
    return dict(months.group_by("month").len().sort("month").iter_rows())


def _validate_records(crashes: pl.DataFrame, expected_rows: int) -> None:
    if crashes.schema != CRASH_SCHEMA:
        raise ValueError("Unexpected crash schema")
    _validate_required_fields(crashes)
    if crashes["collision_id"].n_unique() != crashes.height:
        raise ValueError("Duplicate collision_id in crash data")
    if crashes.height != expected_rows:
        raise ValueError("Crash row count does not match the download manifest")


def _validate_month_coverage(counts: dict[str, int], months: tuple[str, ...]) -> None:
    expected_months = set(months)
    if counts.keys() - expected_months:
        raise ValueError("Crash dates outside the requested period")
    missing = sorted(expected_months - counts.keys())
    if missing:
        raise ValueError(f"NYPD snapshot is missing requested months: {', '.join(missing)}")


def build_parquet(path: Path, snapshot: Path, months: tuple[str, ...]) -> dict[str, int]:
    expected_rows = _verify_snapshot(snapshot, months[-1])
    crashes = _cast_fields(_read_snapshot(snapshot))
    _validate_records(crashes, expected_rows)
    counts = _monthly_counts(crashes)
    _validate_month_coverage(counts, months)
    crashes.write_parquet(path, compression="zstd", compression_level=3, statistics=True, use_pyarrow=False)
    published = pl.read_parquet(path, glob=False, hive_partitioning=False, use_pyarrow=False)
    if published.schema != CRASH_SCHEMA or not published.equals(crashes, null_equal=True):
        raise ValueError("Staged Parquet does not match the validated crash data")
    return counts


def run_import(data_dir: Path, end_month: str) -> Path:
    months = months_ending(end_month)
    data_dir.mkdir(parents=True, exist_ok=True)
    output = data_dir / "crashes.parquet"
    with (data_dir / ".crashes.lock").open("a") as lock:
        acquire_import_lock(lock, data_dir)
        with TemporaryDirectory(prefix=".crashes-build-", dir=data_dir) as directory:
            staged = Path(directory) / output.name
            counts = build_parquet(staged, data_dir / "crashes" / "snapshot.csv", months)
            staged.replace(output)
    logging.info("Published %s crashes to %s: %s", sum(counts.values()), output, counts)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--end-month", default=DEFAULT_END_MONTH)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        run_import(args.data_dir, args.end_month)
    except (OSError, ValueError, RuntimeError, csv.Error, pl.exceptions.PolarsError) as exc:
        parser.exit(1, f"Import failed: {exc}\n")


if __name__ == "__main__":
    main()
