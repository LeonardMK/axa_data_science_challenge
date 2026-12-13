import polars as pl
import pytest

from citibike.dashboard_map import color_limits, map_figure


def activity_data(rows: list[tuple]) -> pl.DataFrame:
    return pl.DataFrame(
        rows,
        schema={
            "month": pl.String,
            "hour": pl.UInt8,
            "endpoint": pl.String,
            "lat": pl.Float64,
            "lon": pl.Float64,
            "trip_count": pl.UInt64,
            "coordinate_status": pl.String,
            "end_month": pl.String,
            "end_hour": pl.UInt8,
        },
        orient="row",
        strict=True,
    )


@pytest.fixture
def activities() -> pl.DataFrame:
    return activity_data(
        [
            ("2025-01", 8, "start", 40.7325, -73.9675, 6, "mapped", None, None),
            ("2025-01", 9, "end", 40.7325, -73.9675, 4, "mapped", None, None),
            ("2025-01", 9, "end", 40.7375, -73.9625, 2, "mapped", None, None),
            ("2025-01", 9, "end", None, None, 10, "missing", None, None),
            ("2025-01", 9, "end", None, None, 20, "outside", None, None),
        ]
    )


@pytest.fixture
def overlaps() -> pl.DataFrame:
    return activity_data(
        [
            ("2025-01", 8, "same_cell", 40.7325, -73.9675, 4, "mapped", "2025-01", 9),
        ]
    )


def test_map_deduplicates_same_cell_and_keeps_raw_values_above_color_cap(
    activities: pl.DataFrame, overlaps: pl.DataFrame
) -> None:
    limits = {"trip_count": 10.0, "trips_per_day": 10.0 / 31, "trip_share": 0.5}
    figure = map_figure(activities, overlaps, 31, limits, "trip_share")
    trace = figure.data[0]

    assert trace.locations == ("40.7325,-73.9675", "40.7375,-73.9625")
    assert trace.customdata[0] == pytest.approx((6, 6, 4, 6 / 31, 0.75))
    assert trace.customdata[1] == pytest.approx((2, 0, 2, 2 / 31, 0.25))
    assert trace.z == pytest.approx((1, 0.5**0.4))
    assert trace.colorbar.ticktext[-1] == "≥ 50%"
    assert trace.type == "choroplethmap"


def test_map_uses_fixed_dataset_volume_limits_and_selected_calendar_days(
    activities: pl.DataFrame, overlaps: pl.DataFrame
) -> None:
    calendar = pl.DataFrame({"month": ["2025-01"], "days": [31]})
    limits = color_limits(activities, calendar)
    selected = activities.filter(pl.col("hour") == 9)
    daily = map_figure(selected, overlaps.clear(), 31, limits, "trips_per_day")
    count = map_figure(selected, overlaps.clear(), 31, limits, "trip_count")

    assert limits == pytest.approx(
        {"trip_count": 10.0, "trips_per_day": 1.0, "trip_share": 1.0}
    )
    assert daily.data[0].customdata[0] == pytest.approx((4, 0, 4, 4 / 31, 4 / 6))
    assert daily.data[0].z[0] == pytest.approx((4 / 31) ** 0.4)
    assert count.data[0].z[0] == pytest.approx(0.4**0.4)
    assert daily.layout.map.uirevision == count.layout.map.uirevision == "nyc-map"


def test_missing_and_outside_only_selection_keeps_basemap(
    activities: pl.DataFrame, overlaps: pl.DataFrame
) -> None:
    selected = activities.filter(pl.col("coordinate_status") != "mapped")
    calendar = pl.DataFrame({"month": ["2025-01"], "days": [31]})
    limits = color_limits(selected, calendar)
    figure = map_figure(selected, overlaps.clear(), 31, limits, "trip_count")

    assert limits == {"trip_count": 1.0, "trips_per_day": 1.0, "trip_share": 0.005}
    assert figure.data[0].locations == ()
    assert figure.data[0].showscale is False
    assert figure.layout.map.style == "carto-positron"
    assert (
        figure.layout.annotations[0].text
        == "No mapped ride endpoints match this selection."
    )
