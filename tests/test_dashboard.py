import polars as pl
import pytest

from citibike.dashboard import create_app
from citibike.dashboard_data import DASHBOARD_SCHEMA

JAN = "2024-01"
FEB = "2024-02"
CELL_A = (40.7425, -73.9875)
CELL_B = (40.7425, -73.9825)
UNMAPPED = (None, None)


@pytest.fixture
def app():
    return create_app(
        pl.DataFrame(
            [
                (JAN, 17, *CELL_A, 4, "mapped"),
                (JAN, 18, *CELL_A, 15, "mapped"),
                (JAN, 18, *CELL_B, 5, "mapped"),
                (JAN, 18, *UNMAPPED, 3, "missing"),
                (JAN, 18, *UNMAPPED, 2, "outside"),
                (JAN, 19, *CELL_A, 7, "mapped"),
                (JAN, 23, *CELL_A, 8, "mapped"),
                (FEB, 11, *UNMAPPED, 9, "missing"),
            ],
            schema=DASHBOARD_SCHEMA,
            orient="row",
        )
    )


def post_callback(app, outputs, inputs, changed):
    with app.server.test_client() as client:
        response = client.post(
            "/_dash-update-component",
            json={
                "output": ".."
                + "...".join(f"{key}.{value}" for key, value in outputs.items())
                + "..",
                "outputs": [
                    {"id": key, "property": value} for key, value in outputs.items()
                ],
                "inputs": [
                    {"id": key, "property": "value", "value": value}
                    for key, value in inputs.items()
                ],
                "state": [],
                "changedPropIds": [f"{changed}.value"],
            },
        )
    assert response.status_code == 200
    return response.get_json()["response"]


def redraw_map(app, months, hours, metric):
    return post_callback(
        app,
        {"trip-map": "figure", "map-description": "children"},
        {"month-filter": months, "hour-filter": hours, "map-metric": metric},
        "map-metric",
    )


def redraw(app, months, hours):
    overview = post_callback(
        app,
        {
            "hour-profile": "figure",
            "month-profile": "figure",
            "total-trips": "children",
            "selection-summary": "children",
            "hour-selection": "children",
        },
        {"month-filter": months, "hour-filter": hours},
        "hour-filter",
    )
    return overview | redraw_map(app, months, hours, "trips_per_day")


def test_dashboard_layout_and_styles_are_served(app):
    with app.server.test_client() as client:
        assert b"Citi Bike trip explorer" in client.get("/").data
        layout = client.get("/_dash-layout")
        assert layout.status_code == 200
        assert b"Trips by start hour" in layout.data
        assert b"carto-positron" in layout.data
        assert b"Share of mapped trips" in layout.data
        assert b"24:00 excluded" in layout.data
        assert b"Each trip appears in the cell where it started." in layout.data
        assert b"NYC map bounds are fixed at every zoom level" in layout.data
        assert b"season-filter" not in layout.data
        assert b"endpoint-filter" not in layout.data
        assert b"Total trips" in layout.data
        assert b"Total points" not in layout.data
        assert b"map-layer" not in layout.data
        assert client.get("/assets/dashboard.css").status_code == 200


def test_half_open_start_time_filter_counts_trips_in_all_views(app):
    result = redraw(app, [JAN], [18, 19])

    assert result["total-trips"]["children"] == "25"
    assert result["hour-selection"]["children"] == "18:00–19:00 (19:00 excluded)"
    assert result["map-description"]["children"] == (
        "Missing start coordinates for 3 trips. "
        "Start coordinates outside NYC map bounds for 2 trips."
    )

    (trace,) = result["trip-map"]["figure"]["data"]
    assert trace["locations"] == ["40.7425,-73.9875", "40.7425,-73.9825"]
    first_cell, second_cell = trace["customdata"]
    assert first_cell == pytest.approx([15, 15 / 31, 15 / 20])
    assert second_cell == pytest.approx([5, 5 / 31, 5 / 20])

    (hourly,) = result["hour-profile"]["figure"]["data"]
    assert hourly["name"] == "Trips"
    assert hourly["x"] == [18]
    assert hourly["y"] == [25]

    (monthly,) = result["month-profile"]["figure"]["data"]
    assert monthly["x"] == ["Jan 2024"]
    assert monthly["y"] == [25]


def test_empty_month_selection_combines_start_months(app):
    full = redraw(app, [], [0, 24])
    february = redraw(app, [FEB], [0, 24])

    assert (
        full["selection-summary"]["children"]
        == "60 calendar days in the selected months"
    )
    assert full["total-trips"]["children"] == "53"
    assert february["total-trips"]["children"] == "9"

    (monthly,) = full["month-profile"]["figure"]["data"]
    assert monthly["x"] == ["Jan 2024", "Feb 2024"]
    assert monthly["y"] == [44, 9]


@pytest.mark.parametrize(
    ("months", "hours", "annotation"),
    [
        (["2023-12"], [0, 24], "No months match these filters."),
        ([JAN], [18, 18], "The selected time range is empty."),
    ],
)
def test_empty_selection_has_zero_trips_and_no_map_cells(
    app, months, hours, annotation
):
    result = redraw(app, months, hours)

    assert result["total-trips"]["children"] == "0"
    hourly = result["hour-profile"]["figure"]
    assert hourly["data"] == []
    assert hourly["layout"]["annotations"][0]["text"] == annotation
    assert result["trip-map"]["figure"]["data"][0]["locations"] == []


def test_trips_without_start_coordinates_still_count_in_charts(app):
    result = redraw(app, [FEB], [11, 12])

    assert result["total-trips"]["children"] == "9"
    assert (
        result["map-description"]["children"]
        == "Missing start coordinates for 9 trips."
    )
    assert result["trip-map"]["figure"]["layout"]["annotations"]
    (hourly,) = result["hour-profile"]["figure"]["data"]
    assert hourly["y"] == [9]


def test_color_metric_changes_preserve_map_geometry_and_hover_counts(app):
    share = redraw_map(app, [JAN], [18, 19], "trip_share")["trip-map"]["figure"]
    count = redraw_map(app, [JAN], [18, 19], "trip_count")["trip-map"]["figure"]
    (share_trace,) = share["data"]
    (count_trace,) = count["data"]

    assert share_trace["type"] == count_trace["type"] == "choroplethmap"
    assert share_trace["geojson"] == count_trace["geojson"]
    assert share_trace["z"] != count_trace["z"]
    assert share_trace["customdata"] == count_trace["customdata"]
    assert share["layout"]["map"]["uirevision"] == count["layout"]["map"]["uirevision"]
