"""Export the extracted Citi Bike monthly operating reports to Parquet."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl

from .periods import months_ending

REPORT_END_MONTH = "2026-04"
REPORT_SCHEMA = pl.Schema(
    {
        "report_month": pl.String,
        "reported_crashes": pl.Int64,
        "reported_trips": pl.Int64,
        "annual_member_trips": pl.Int64,
        "casual_member_trips": pl.Int64,
        "reported_annual_memberships": pl.Int64,
        "total_trip_distance_miles": pl.Int64,
        "source_pdf": pl.String,
        "ridership_page": pl.Int64,
        "incident_reporting_page": pl.Int64,
    }
)


def read_operating_reports(source: Path) -> pl.DataFrame:
    reports = pl.read_csv(
        source, has_header=True, separator=",", encoding="utf8", infer_schema=False, glob=False
    )
    if reports.columns != REPORT_SCHEMA.names():
        raise ValueError("Unexpected operating report CSV header.")
    if any(reports.null_count().row(0)):
        raise ValueError("The operating report CSV contains missing values.")
    if tuple(reports["report_month"].sort()) != months_ending(REPORT_END_MONTH):
        raise ValueError("Expected one operating report row per month from May 2025 through April 2026.")
    return reports.cast(REPORT_SCHEMA, strict=True)


def export_operating_reports(data_dir: Path) -> Path:
    reports_dir = data_dir / "operating_reports"
    reports = read_operating_reports(reports_dir / "monthly_operating_metrics.csv")
    output = reports_dir / "monthly_operating_metrics.parquet"
    with TemporaryDirectory(prefix=".operating-reports-build-", dir=reports_dir) as directory:
        staged = Path(directory) / output.name
        reports.write_parquet(staged, compression="zstd", compression_level=3, statistics=True, use_pyarrow=False)
        verified = pl.read_parquet(staged, glob=False, hive_partitioning=False, use_pyarrow=False)
        if verified.schema != REPORT_SCHEMA or not verified.equals(reports, null_equal=True):
            raise ValueError("Staged Parquet does not match the operating report CSV.")
        staged.replace(output)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        output = export_operating_reports(args.data_dir)
    except (OSError, ValueError, pl.exceptions.PolarsError) as exc:
        parser.exit(1, f"Export failed: {exc}\n")
    print(output)


if __name__ == "__main__":
    main()
