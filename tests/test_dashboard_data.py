import sqlite3
from contextlib import closing

import polars as pl
import pytest

from citibike import dashboard_data
from citibike.dashboard_data import DASHBOARD_SCHEMA, prepare_dashboard_data
from citibike.load import CREATE_TRIPS, INSERT_TRIP
from citibike.period import months_ending


def _insert_ride(connection, ride_id, started_at, ended_at, start, end):
    connection.execute(
        INSERT_TRIP,
        (
            ride_id,
            "classic_bike",
            started_at,
            ended_at,
            None,
            None,
            None,
            None,
            *start,
            *end,
            "member",
            "2026-02",
        ),
    )


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "source rides?.sqlite"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(CREATE_TRIPS)
        rides = (
            (
                "january",
                "2026-01-31 23:59:59.999",
                "2026-02-01 00:00:00",
                (40.711, -73.998),
                (40.712, -73.996),
            ),
            (
                "first",
                "2026-02-01 00:00:00.010",
                "2026-02-01 00:15:00",
                (40.711, -73.998),
                (None, -73.99),
            ),
            (
                "second",
                "2026-02-01 00:59:59.999",
                "2026-02-01 01:00:00",
                (40.712, -73.996),
                (0.0, 0.0),
            ),
            (
                "third",
                "2026-02-28 23:59:59.999",
                "2026-03-01 00:00:00",
                (40.71, None),
                (40.721, -73.991),
            ),
            (
                "march",
                "2026-03-01 00:00:00.000",
                "2026-03-01 00:30:00",
                (40.71, -74.00),
                (40.72, -73.99),
            ),
        )
        for ride in rides:
            _insert_ride(connection, *ride)
    return path


def test_prepares_month_and_merges_batches_by_grid_cell(
    database, tmp_path, monkeypatch
):
    monkeypatch.setattr(dashboard_data, "BATCH_SIZE", 1)
    output = tmp_path / "analytics" / "trips.parquet"
    source_bytes = database.read_bytes()

    assert prepare_dashboard_data(database, output, "2026-02", "2026-02") == output

    result = pl.read_parquet(output)
    assert result.schema == DASHBOARD_SCHEMA
    assert result.rows() == [
        ("2026-02", 0, "end", None, None, 1, "missing", None, None),
        ("2026-02", 0, "end", 40.7125, -73.9975, 1, "mapped", None, None),
        ("2026-02", 0, "start", 40.7125, -73.9975, 2, "mapped", None, None),
        ("2026-02", 1, "end", None, None, 1, "outside", None, None),
        ("2026-02", 23, "start", None, None, 1, "missing", None, None),
    ]
    assert database.read_bytes() == source_bytes


def test_counts_every_month_in_the_default_calendar_window(tmp_path):
    path = tmp_path / "trips.sqlite"
    end_month = "2026-11"
    months = months_ending(end_month)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(CREATE_TRIPS)
        for month in months:
            _insert_ride(
                connection,
                month,
                f"{month}-17 12:00:00",
                f"{month}-17 12:30:00",
                (40.71, -74),
                (40.72, -73.99),
            )

    output = prepare_dashboard_data(path, tmp_path / "trips.parquet", end_month)
    result = pl.read_parquet(output)
    assert result.get_column("month").unique().sort().to_list() == list(months)
    assert result.get_column("trip_count").sum() == 24


def test_accepts_an_explicit_period_spanning_years(tmp_path):
    path = tmp_path / "trips.sqlite"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(CREATE_TRIPS)
        for month in ("2025-12", "2026-01"):
            _insert_ride(
                connection,
                month,
                f"{month}-17 12:00:00",
                f"{month}-17 12:30:00",
                (40.71, -74),
                (40.72, -73.99),
            )

    output = prepare_dashboard_data(
        path, tmp_path / "trips.parquet", "2026-01", "2025-12"
    )
    assert pl.read_parquet(output).get_column("month").to_list() == [
        "2025-12",
        "2025-12",
        "2026-01",
        "2026-01",
    ]


def test_missing_month_preserves_existing_output(database, tmp_path):
    output = tmp_path / "analytics.parquet"
    output.write_bytes(b"existing dashboard")
    with pytest.raises(ValueError, match="No trip endpoints in 2026-04"):
        prepare_dashboard_data(database, output, "2026-04", "2026-02")
    assert output.read_bytes() == b"existing dashboard"


def test_rejects_missing_database_before_creating_output(tmp_path):
    output = tmp_path / "analytics.parquet"
    with pytest.raises(FileNotFoundError, match="Run the Citi Bike import first"):
        prepare_dashboard_data(
            tmp_path / "missing.sqlite", output, "2026-02", "2026-02"
        )
    assert not output.exists()


def test_reports_an_incompatible_database(tmp_path):
    path = tmp_path / "wrong.sqlite"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE unrelated (id INTEGER)")
    with pytest.raises(ValueError, match="Cannot read the PR #4 trip schema"):
        prepare_dashboard_data(path, tmp_path / "trips.parquet", "2026-02", "2026-02")


def test_rejects_database_as_output_through_another_path(database, tmp_path):
    alias = tmp_path / "source-alias.sqlite"
    alias.hardlink_to(database)
    with pytest.raises(ValueError, match="output must differ"):
        prepare_dashboard_data(database, alias, "2026-02", "2026-02")


@pytest.mark.parametrize(
    ("start_month", "message"),
    [
        ("2026-03", "start month must be on or before"),
        ("2026-2", "Expected a month in YYYY-MM format"),
    ],
)
def test_rejects_invalid_explicit_period(database, tmp_path, start_month, message):
    with pytest.raises(ValueError, match=message):
        prepare_dashboard_data(
            database, tmp_path / "analytics.parquet", "2026-02", start_month
        )


@pytest.mark.parametrize("start_month", [None, "9999-12"])
def test_rejects_a_period_without_a_representable_upper_bound(
    database, tmp_path, start_month
):
    with pytest.raises(
        ValueError, match="9999-12 has no representable following month"
    ):
        prepare_dashboard_data(
            database, tmp_path / "analytics.parquet", "9999-12", start_month
        )


def test_grid_edges_assign_exact_boundaries_to_the_next_cell(tmp_path):
    path = tmp_path / "trips.sqlite"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(CREATE_TRIPS)
        for ride_id, lat, lon in (
            ("exact", 40.355, -74.4),
            ("below", 40.35499999, -74.39500001),
            ("southern_limit", 40.3, -74.395),
        ):
            _insert_ride(
                connection,
                ride_id,
                "2026-02-01 00:00:00",
                "2026-02-01 00:30:00",
                (lat, lon),
                (None, None),
            )

    output = prepare_dashboard_data(
        path, tmp_path / "trips.parquet", "2026-02", "2026-02"
    )
    starts = pl.read_parquet(output).filter(pl.col("endpoint") == "start")
    assert starts["lat"].to_list() == pytest.approx([40.3025, 40.3525, 40.3575])
    assert starts["lon"].to_list() == pytest.approx([-74.3925, -74.3975, -74.3975])
    assert starts["trip_count"].to_list() == [1, 1, 1]


def test_aggregates_same_cell_corrections_by_both_endpoint_times(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard_data, "BATCH_SIZE", 1)
    path = tmp_path / "trips.sqlite"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(CREATE_TRIPS)
        for ride_id, ended_at, end in (
            ("same-one", "2026-02-15 18:30:00", (40.712, -73.996)),
            ("same-two", "2026-02-15 18:30:00", (40.712, -73.996)),
            ("later", "2026-02-15 19:00:00", (40.712, -73.996)),
            ("distinct", "2026-02-15 19:00:00", (40.721, -73.991)),
        ):
            _insert_ride(
                connection,
                ride_id,
                "2026-02-15 17:59:00",
                ended_at,
                (40.711, -73.998),
                end,
            )

    output = prepare_dashboard_data(
        path, tmp_path / "trips.parquet", "2026-02", "2026-02"
    )
    assert pl.read_parquet(output).rows() == [
        ("2026-02", 17, "same_cell", 40.7125, -73.9975, 2, "mapped", "2026-02", 18),
        ("2026-02", 17, "same_cell", 40.7125, -73.9975, 1, "mapped", "2026-02", 19),
        ("2026-02", 17, "start", 40.7125, -73.9975, 4, "mapped", None, None),
        ("2026-02", 18, "end", 40.7125, -73.9975, 2, "mapped", None, None),
        ("2026-02", 19, "end", 40.7125, -73.9975, 1, "mapped", None, None),
        ("2026-02", 19, "end", 40.7225, -73.9925, 1, "mapped", None, None),
    ]


def test_accepts_a_month_with_only_arrivals_and_corrects_across_months(tmp_path):
    path = tmp_path / "trips.sqlite"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(CREATE_TRIPS)
        _insert_ride(
            connection,
            "late",
            "2026-02-28 23:59:59.999",
            "2026-03-01 00:00:00",
            (40.711, -73.998),
            (40.712, -73.996),
        )

    output = prepare_dashboard_data(
        path, tmp_path / "trips.parquet", "2026-03", "2026-02"
    )
    assert pl.read_parquet(output).rows() == [
        ("2026-02", 23, "same_cell", 40.7125, -73.9975, 1, "mapped", "2026-03", 0),
        ("2026-02", 23, "start", 40.7125, -73.9975, 1, "mapped", None, None),
        ("2026-03", 0, "end", 40.7125, -73.9975, 1, "mapped", None, None),
    ]


def test_rejects_an_empty_requested_window(database, tmp_path):
    with pytest.raises(ValueError, match="No trip endpoints in 2026-04"):
        prepare_dashboard_data(
            database, tmp_path / "trips.parquet", "2026-04", "2026-04"
        )
