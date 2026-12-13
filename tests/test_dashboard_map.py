import polars as pl
import pytest

from axa_data_science_challenge.app.data import DASHBOARD_SCHEMA
from axa_data_science_challenge.app.map import color_limits, map_figure


@pytest.fixture
def trips() -> pl.DataFrame:
    return pl.DataFrame(
        [
            ("2025-01", 8, 40.7325, -73.9675, 6, "mapped"),
            ("2025-01", 9, 40.7325, -73.9675, 4, "mapped"),
            ("2025-01", 9, 40.7375, -73.9625, 2, "mapped"),
            ("2025-01", 9, None, None, 10, "missing"),
            ("2025-01", 9, None, None, 20, "outside"),
        ],
        schema=DASHBOARD_SCHEMA,
        orient="row",
        strict=True,
    )


def test_map_combines_start_hours_and_keeps_raw_values_above_color_cap(
    trips: pl.DataFrame,
) -> None:
    limits = {"trip_count": 10.0, "trips_per_day": 10.0 / 31, "trip_share": 0.5}
    figure = map_figure(trips, 31, limits, "trip_share")
    trace = figure.data[0]

    assert trace.locations == ("40.7325,-73.9675", "40.7375,-73.9625")
    assert trace.customdata[0] == pytest.approx((10, 10 / 31, 10 / 12))
    assert trace.customdata[1] == pytest.approx((2, 2 / 31, 2 / 12))
    assert trace.z == pytest.approx((1, (1 / 3) ** 0.4))
    assert trace.colorbar.ticktext[-1] == "≥ 50%"
    assert trace.type == "choroplethmap"


def test_map_uses_fixed_dataset_volume_limits_and_selected_calendar_days(
    trips: pl.DataFrame,
) -> None:
    calendar = pl.DataFrame({"month": ["2025-01"], "days": [31]})
    limits = color_limits(trips, calendar)
    selected = trips.filter(pl.col("hour") == 9)
    daily = map_figure(selected, 31, limits, "trips_per_day")
    count = map_figure(selected, 31, limits, "trip_count")

    assert limits == pytest.approx(
        {"trip_count": 10.0, "trips_per_day": 1.0, "trip_share": 1.0}
    )
    assert daily.data[0].customdata[0] == pytest.approx((4, 4 / 31, 4 / 6))
    assert daily.data[0].z[0] == pytest.approx((4 / 31) ** 0.4)
    assert count.data[0].z[0] == pytest.approx(0.4**0.4)
    assert daily.layout.map.uirevision == count.layout.map.uirevision == "nyc-map"


def test_missing_and_outside_only_selection_keeps_basemap(trips: pl.DataFrame) -> None:
    selected = trips.filter(pl.col("coordinate_status") != "mapped")
    calendar = pl.DataFrame({"month": ["2025-01"], "days": [31]})
    limits = color_limits(selected, calendar)
    figure = map_figure(selected, 31, limits, "trip_count")

    assert limits == {"trip_count": 1.0, "trips_per_day": 1.0, "trip_share": 0.005}
    assert figure.data[0].locations == ()
    assert figure.data[0].showscale is False
    assert figure.layout.map.style == "carto-positron"
    assert figure.layout.annotations[0].text == "No mapped trips match this selection."
