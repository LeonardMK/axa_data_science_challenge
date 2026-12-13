from pathlib import Path
from unittest.mock import patch

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from src.app.cli import (
    ENDPOINT_DASHBOARD_SCHEMA,
    load_dashboard_data,
    main,
)
from src.app.data import DASHBOARD_SCHEMA
from src.periods import DEFAULT_END_MONTH


def dashboard_data():
    return pl.DataFrame(
        {
            "month": ["2026-02"],
            "hour": [7],
            "lat": [40.7025],
            "lon": [-73.9925],
            "trip_count": [3],
            "coordinate_status": ["mapped"],
        },
        schema=DASHBOARD_SCHEMA,
    )


@pytest.mark.parametrize(
    ("month_flags", "end_month", "start_month"),
    [
        ([], DEFAULT_END_MONTH, None),
        (["--end-month", "2026-02", "--start-month", "2026-02"], "2026-02", "2026-02"),
    ],
)
def test_prepare_uses_requested_calendar_window(
    month_flags, end_month, start_month, capsys
):
    with patch(
        "src.app.cli.prepare_dashboard_data",
        return_value=Path("analysis.parquet"),
    ) as prepare:
        main(
            [
                "prepare",
                "--trips",
                "trips.parquet",
                "--output",
                "analysis.parquet",
                *month_flags,
            ]
        )
    prepare.assert_called_once_with(
        Path("trips.parquet"), Path("analysis.parquet"), end_month, start_month
    )
    assert "analysis.parquet" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("serve_flags", "host", "port"),
    [
        ([], "127.0.0.1", 8050),
        (["--host", "0.0.0.0", "--port", "8123"], "0.0.0.0", 8123),
    ],
)
def test_serve_reads_parquet_and_starts_dash(tmp_path, serve_flags, host, port):
    path = tmp_path / "dashboard.parquet"
    crash_path = tmp_path / "crashes.parquet"
    data = dashboard_data()
    data.write_parquet(path)
    with (
        patch("src.app.crash_overlay.load_crashes") as load_crashes,
        patch("src.app.dashboard.create_app") as create_app,
    ):
        main(["serve", "--data", str(path), "--crashes", str(crash_path), *serve_flags])
    load_crashes.assert_called_once_with(crash_path)
    assert_frame_equal(create_app.call_args.args[0], data)
    assert create_app.call_args.args[1] is load_crashes.return_value
    create_app.return_value.run.assert_called_once_with(
        host=host, port=port, debug=False
    )


def test_serve_requires_the_default_crash_data(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    dashboard_data().write_parquet(data_dir / "dashboard.parquet")
    with pytest.raises(SystemExit) as failure:
        main([])
    assert failure.value.code == 1
    assert "data/crashes.parquet" in capsys.readouterr().err


@pytest.mark.parametrize(
    "case", ["missing", "corrupt", "missing_column", "invalid_hour", "empty", "legacy"]
)
def test_serve_rejects_unusable_data_with_rebuild_instruction(tmp_path, case):
    path = tmp_path / "dashboard.parquet"
    if case == "corrupt":
        path.write_text("wrong format", encoding="utf-8")
    datasets = {
        "missing_column": dashboard_data().drop("lat"),
        "invalid_hour": dashboard_data().with_columns(pl.col("hour").cast(pl.String)),
        "empty": dashboard_data().clear(),
        "legacy": dashboard_data()
        .drop("coordinate_status")
        .with_columns(pl.lit("start").alias("endpoint")),
    }
    if case in datasets:
        datasets[case].write_parquet(path)
    with pytest.raises(ValueError, match="prepare.*rebuild"):
        load_dashboard_data(path)


def test_loads_only_departures_from_an_existing_endpoint_aggregate(tmp_path):
    path = tmp_path / "existing-dashboard.parquet"
    data = pl.DataFrame(
        [
            ("2026-02", 7, 40.7025, -73.9925, 3, "mapped", "start", None, None),
            ("2026-02", 8, 40.7025, -73.9925, 3, "mapped", "end", None, None),
            ("2026-02", 7, 40.7025, -73.9925, 3, "mapped", "same_cell", "2026-02", 8),
        ],
        schema=ENDPOINT_DASHBOARD_SCHEMA,
        orient="row",
    )
    data.write_parquet(path)

    assert_frame_equal(load_dashboard_data(path), dashboard_data())


def test_prepare_reports_failures_on_standard_error(capsys):
    with patch(
        "src.app.cli.prepare_dashboard_data",
        side_effect=ValueError("Missing month"),
    ):
        with pytest.raises(SystemExit) as failure:
            main(
                [
                    "prepare",
                    "--trips",
                    "trips.parquet",
                    "--output",
                    "analysis.parquet",
                ]
            )
    assert failure.value.code == 1
    assert capsys.readouterr().err == "Dashboard prepare failed: Missing month\n"
