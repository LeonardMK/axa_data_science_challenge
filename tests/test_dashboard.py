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
                (JAN, 17, "start", *CELL_A, 4, "mapped", None, None),
                (JAN, 18, "end", *CELL_A, 4, "mapped", None, None),
                (JAN, 17, "same_cell", *CELL_A, 4, "mapped", JAN, 18),
                (JAN, 18, "start", *CELL_A, 6, "mapped", None, None),
                (JAN, 18, "end", *CELL_A, 6, "mapped", None, None),
                (JAN, 18, "same_cell", *CELL_A, 6, "mapped", JAN, 18),
                (JAN, 18, "start", *CELL_A, 7, "mapped", None, None),
                (JAN, 19, "end", *CELL_A, 7, "mapped", None, None),
                (JAN, 18, "same_cell", *CELL_A, 7, "mapped", JAN, 19),
                (JAN, 23, "start", *CELL_A, 8, "mapped", None, None),
                (FEB, 0, "end", *CELL_A, 8, "mapped", None, None),
                (JAN, 23, "same_cell", *CELL_A, 8, "mapped", FEB, 0),
                (JAN, 18, "start", *UNMAPPED, 3, "missing", None, None),
                (JAN, 18, "end", *CELL_A, 3, "mapped", None, None),
                (JAN, 18, "start", *CELL_A, 2, "mapped", None, None),
                (JAN, 18, "end", *UNMAPPED, 2, "outside", None, None),
                (JAN, 18, "start", *CELL_A, 5, "mapped", None, None),
                (JAN, 18, "end", *CELL_B, 5, "mapped", None, None),
                (FEB, 11, "start", *UNMAPPED, 9, "missing", None, None),
                (FEB, 11, "end", *UNMAPPED, 9, "missing", None, None),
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
            "total-points": "children",
            "mapped-points": "children",
            "unmapped-points": "children",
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
        assert b"Hourly starts and ends" in layout.data
        assert b"carto-positron" in layout.data
        assert b"Share of mapped ride" in layout.data
        assert b"24:00 excluded" in layout.data
        assert b"even when both selected points share it" in layout.data
        assert b"NYC map bounds are fixed at every zoom level" in layout.data
        assert b"season-filter" not in layout.data
        assert b"endpoint-filter" not in layout.data
        assert b"map-layer" not in layout.data
        assert client.get("/assets/dashboard.css").status_code == 200


def test_half_open_hour_filters_start_and_end_independently(app):
    result = redraw(app, [JAN], [18, 19])

    assert result["total-points"]["children"] == "43"
    assert result["mapped-points"]["children"] == "38"
    assert result["unmapped-points"]["children"] == "5"
    assert result["hour-selection"]["children"] == "18:00–19:00 (19:00 excluded)"
    assert (
        result["selection-summary"]["children"]
        == "31 calendar days in the selected months"
    )
    assert result["map-description"]["children"] == (
        "Missing coordinates for 3 starts and 0 ends. "
        "Outside NYC map bounds for 0 starts and 2 ends."
    )

    (trace,) = result["trip-map"]["figure"]["data"]
    assert trace["locations"] == ["40.7425,-73.9875", "40.7425,-73.9825"]
    first_cell, second_cell = trace["customdata"]
    assert first_cell == pytest.approx([27, 20, 13, 27 / 31, 27 / 32])
    assert second_cell == pytest.approx([5, 0, 5, 5 / 31, 5 / 32])

    starts, ends = result["hour-profile"]["figure"]["data"]
    assert starts["name"] == "Starts"
    assert ends["name"] == "Ends"
    assert starts["x"] == ends["x"] == [18]
    assert starts["y"] == pytest.approx([23 / 31])
    assert ends["y"] == pytest.approx([20 / 31])
    assert starts["customdata"] == [23]
    assert ends["customdata"] == [20]


def test_empty_month_selection_includes_both_sides_of_cross_month_rides(app):
    full = redraw(app, [], [0, 24])
    february = redraw(app, [FEB], [0, 24])

    assert (
        full["selection-summary"]["children"]
        == "60 calendar days in the selected months"
    )
    full_starts, full_ends = full["month-profile"]["figure"]["data"]
    assert full_starts["x"] == full_ends["x"] == ["Jan 2024", "Feb 2024"]
    assert full_starts["customdata"] == [[35, 31], [9, 29]]
    assert full_ends["customdata"] == [[27, 31], [17, 29]]
    full_map = full["trip-map"]["figure"]["data"][0]["customdata"][0]
    february_map = february["trip-map"]["figure"]["data"][0]["customdata"][0]
    assert full_map[:3] == [35, 32, 28]
    assert february_map == pytest.approx([8, 0, 8, 8 / 29, 1])


@pytest.mark.parametrize(
    ("months", "hours", "annotation"),
    [
        (["2023-12"], [0, 24], "No months match these filters."),
        ([JAN], [18, 18], "The selected time range is empty."),
    ],
)
def test_empty_selection_has_zero_points_and_no_map_cells(
    app, months, hours, annotation
):
    result = redraw(app, months, hours)

    assert result["total-points"]["children"] == "0"
    assert result["mapped-points"]["children"] == "0"
    assert result["unmapped-points"]["children"] == "0"
    hourly = result["hour-profile"]["figure"]
    assert hourly["data"] == []
    assert hourly["layout"]["annotations"][0]["text"] == annotation
    assert result["trip-map"]["figure"]["data"][0]["locations"] == []


def test_no_mapped_points_remain_in_temporal_charts(app):
    result = redraw(app, [FEB], [11, 12])

    assert result["total-points"]["children"] == "18"
    assert result["mapped-points"]["children"] == "0"
    assert result["unmapped-points"]["children"] == "18"
    assert (
        result["map-description"]["children"]
        == "Missing coordinates for 9 starts and 9 ends."
    )
    assert result["trip-map"]["figure"]["layout"]["annotations"]
    assert [
        series["customdata"] for series in result["hour-profile"]["figure"]["data"]
    ] == [
        [9],
        [9],
    ]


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
