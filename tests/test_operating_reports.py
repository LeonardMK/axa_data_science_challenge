import csv
from pathlib import Path

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from axa_data_science_challenge.operating_reports import (
    REPORT_SCHEMA,
    export_operating_reports,
)

REPORT_MONTHS = (
    "2025-05", "2025-06", "2025-07", "2025-08", "2025-09", "2025-10",
    "2025-11", "2025-12", "2026-01", "2026-02", "2026-03", "2026-04",
)


@pytest.fixture
def report_csv(tmp_path: Path) -> tuple[Path, list[tuple]]:
    report_dir = tmp_path / "operating_reports"
    report_dir.mkdir()
    rows = [
        (month, 0 if month == "2026-02" else 7, 100, 80, 20, 50, 150, f"{month}.pdf", 3, 4)
        for month in REPORT_MONTHS
    ]
    source = report_dir / "monthly_operating_metrics.csv"
    with source.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(REPORT_SCHEMA.names())
        writer.writerows(rows)
    return source, rows


def test_export_preserves_all_csv_values_and_types(report_csv):
    source, rows = report_csv
    output = export_operating_reports(source.parents[1])

    assert output == source.with_suffix(".parquet")
    expected = pl.DataFrame(rows, schema=REPORT_SCHEMA, orient="row")
    actual = pl.read_parquet(output, glob=False, hive_partitioning=False, use_pyarrow=False)
    assert_frame_equal(actual, expected)
    assert actual.filter(pl.col("report_month") == "2026-02")["reported_crashes"].item() == 0


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("reported_crashes", "reported_accidents", "Unexpected operating report CSV header"),
        ("2026-04,7", "2026-02,7", "Expected one operating report row per month"),
        ("2026-02,0", "2026-02,", "contains missing values"),
        ("2026-02,0", "2026-02,0.5", "conversion from"),
    ],
)
def test_invalid_csv_leaves_existing_parquet_in_place(report_csv, old, new, message):
    source, _ = report_csv
    output = export_operating_reports(source.parents[1])
    previous_output = output.read_bytes()
    source.write_text(source.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")

    with pytest.raises((ValueError, pl.exceptions.InvalidOperationError), match=message):
        export_operating_reports(source.parents[1])

    assert output.read_bytes() == previous_output
