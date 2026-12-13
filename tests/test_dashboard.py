from datetime import date

import polars as pl
import pytest

from src.app.brand import COLORS, TRIP_RAMP
from src.app.crash_overlay import CRASH_FIELDS
from src.app.dashboard import create_app
from src.app.data import DASHBOARD_SCHEMA
from src.crashes.schema import CRASH_SCHEMA

JAN = "2024-01"
FEB = "2024-02"
CELL_A = (40.7425, -73.9875)
CELL_B = (40.7425, -73.9825)
UNMAPPED = (None, None)


@pytest.fixture
def trips():
    return pl.DataFrame(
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


@pytest.fixture
def app(trips, collisions):
    return create_app(trips, collisions)


def post_callback(app, outputs, inputs, changed):
    output_list = [{"id": key, "property": prop} for key, prop in outputs.items()]
    callback_keys = [f"{key}.{prop}" for key, prop in outputs.items()]
    input_props = [
        {"id": key, "property": "value", "value": value}
        for key, value in inputs.items()
    ]
    with app.server.test_client() as client:
        response = client.post(
            "/_dash-update-component",
            json={
                "output": ".." + "...".join(callback_keys) + "..",
                "outputs": output_list,
                "inputs": input_props,
                "state": [],
                "changedPropIds": [f"{changed}.value"],
            },
        )
    assert response.status_code == 200
    return response.get_json()["response"]


def redraw_map(app, months, hours, metric):
    return post_callback(
        app,
        {
            "trip-map": "figure",
            "map-description": "children",
            "map-legend": "children",
        },
        {
            "month-filter": months,
            "hour-filter": hours,
            "map-metric": metric,
        },
        "map-metric",
    )


def redraw_overview(app, months, hours):
    return post_callback(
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


def redraw(app, months, hours):
    return redraw_overview(app, months, hours) | redraw_map(
        app, months, hours, "trips_per_day"
    )


def test_dashboard_layout_and_styles_are_served(app):
    with app.server.test_client() as client:
        index = client.get("/").data
        assert b"Bike Share Cover | Citi Bike trip explorer" in index
        for role, value in COLORS.items():
            assert f"--{role}: {value};".encode() in index
        layout = client.get("/_dash-layout")
        assert layout.status_code == 200
        assert b"Bike Share Cover" in layout.data
        assert b"Trips and crashes by local hour" in layout.data
        assert b"Cyclist-involved crashes" in layout.data
        assert b"scattermap" in layout.data
        assert b"show-crashes" not in layout.data
        assert b"crash-details" not in layout.data
        assert b"clear-crash-cell" not in layout.data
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
        assert b"claim-capacity" not in layout.data
        assert b"operating-report-rate" not in layout.data
        styles = client.get("/assets/dashboard.css")
        assert styles.status_code == 200
        assert b"--Dash-Fill-Interactive-Strong: var(--accent)" in styles.data


def test_half_open_start_time_filter_counts_trips_in_all_views(app):
    result = redraw(app, [JAN], [18, 19])

    assert result["total-trips"]["children"] == "25"
    assert result["hour-selection"]["children"] == "18:00–19:00 (19:00 excluded)"
    assert result["map-description"]["children"] == (
        "Missing start coordinates for 3 trips. "
        "Start coordinates outside NYC map bounds for 2 trips. "
        "Crashes omitted from the map for invalid or missing coordinates: 2."
    )

    trace = result["trip-map"]["figure"]["data"][0]
    assert trace["locations"] == ["40.7425,-73.9875", "40.7425,-73.9825"]
    first_cell, second_cell = trace["customdata"]
    assert first_cell == pytest.approx([15, 15 / 31, 15 / 20])
    assert second_cell == pytest.approx([5, 5 / 31, 5 / 20])

    hourly = result["hour-profile"]["figure"]["data"][0]
    assert hourly["name"] == "Trips"
    assert hourly["x"] == [18]
    assert hourly["y"] == [25]

    monthly = result["month-profile"]["figure"]["data"][0]
    assert monthly["x"] == ["Jan 2024"]
    assert monthly["y"] == [25]


def test_reset_month_selection_combines_start_months(app):
    with app.server.test_client() as client:
        response = client.post(
            "/_dash-update-component",
            json={
                "output": "month-filter.value",
                "outputs": {"id": "month-filter", "property": "value"},
                "inputs": [{"id": "reset-months", "property": "n_clicks", "value": 1}],
                "state": [],
                "changedPropIds": ["reset-months.n_clicks"],
            },
        )
    assert response.status_code == 200
    selection = response.get_json()["response"]["month-filter"]["value"]
    assert selection == [JAN, FEB]
    full = redraw(app, selection, [0, 24])
    february = redraw(app, [FEB], [0, 24])

    assert (
        full["selection-summary"]["children"]
        == "60 calendar days in the selected months"
    )
    assert full["total-trips"]["children"] == "53"
    assert february["total-trips"]["children"] == "9"

    monthly = full["month-profile"]["figure"]["data"][0]
    assert monthly["x"] == ["Jan 2024", "Feb 2024"]
    assert monthly["y"] == [44, 9]


@pytest.mark.parametrize(
    ("months", "hours", "annotation"),
    [
        ([], [0, 24], "No months match these filters."),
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
        == "Missing start coordinates for 9 trips. "
        "Crashes omitted from the map for invalid or missing coordinates: 0."
    )
    assert result["trip-map"]["figure"]["layout"]["annotations"]
    hourly = result["hour-profile"]["figure"]["data"][0]
    assert hourly["y"] == [9]


def test_color_metric_changes_preserve_map_geometry_and_hover_counts(app):
    share = redraw_map(app, [JAN], [18, 19], "trip_share")["trip-map"]["figure"]
    count = redraw_map(app, [JAN], [18, 19], "trip_count")["trip-map"]["figure"]
    share_trace, share_crashes = share["data"]
    count_trace, count_crashes = count["data"]

    assert share_trace["type"] == count_trace["type"] == "choroplethmap"
    assert share_trace["geojson"] == count_trace["geojson"]
    assert share_trace["z"] != count_trace["z"]
    assert share_trace["customdata"] == count_trace["customdata"]
    assert share_crashes == count_crashes
    assert share["layout"]["map"]["uirevision"] == count["layout"]["map"]["uirevision"]


@pytest.fixture
def collisions():
    rows = [
        (
            "one",
            date(2024, 1, 1),
            "18:00",
            *CELL_A,
            2,
            0,
            "Pedicab",
            " E-bike ",
            None,
            None,
            "Bike",
        ),
        (
            "one",
            date(2024, 1, 1),
            "18:00",
            *CELL_A,
            2,
            0,
            "Pedicab",
            " E-bike ",
            None,
            None,
            "Bike",
        ),
        (
            "two",
            date(2024, 1, 2),
            "18:59",
            40.7525,
            -73.9925,
            0,
            1,
            None,
            None,
            None,
            None,
            "BIKE",
        ),
        (
            "three",
            date(2024, 1, 2),
            "18:12",
            None,
            None,
            1,
            0,
            "Bicyclist",
            None,
            None,
            None,
            None,
        ),
        (
            "four",
            date(2024, 1, 3),
            "18:12",
            0.0,
            0.0,
            0,
            0,
            "Electric Bike",
            None,
            None,
            None,
            None,
        ),
        (
            "five",
            date(2024, 1, 3),
            "18:12",
            *CELL_A,
            1,
            0,
            "Pedicab",
            "Sedan",
            None,
            None,
            None,
        ),
        (
            "six",
            date(2024, 1, 4),
            "18:12",
            *CELL_A,
            1,
            0,
            "Dirt Bike",
            "E-scooter",
            None,
            None,
            None,
        ),
        (
            "seven",
            date(2024, 1, 4),
            "19:00",
            *CELL_A,
            0,
            1,
            "Bicycle",
            None,
            None,
            None,
            None,
        ),
        (
            "eight",
            date(2024, 2, 1),
            "18:00",
            *CELL_A,
            3,
            0,
            "Ebike",
            None,
            None,
            None,
            None,
        ),
    ]
    return pl.DataFrame(
        rows,
        schema={column: CRASH_SCHEMA[column] for column in CRASH_FIELDS},
        orient="row",
    )


def test_crash_charts_share_trip_filters_and_count_collisions_once(trips, collisions):
    app = create_app(trips, collisions)
    filtered = redraw_overview(app, [JAN], [18, 19])
    hour = filtered["hour-profile"]["figure"]
    month = filtered["month-profile"]["figure"]

    for figure in (hour, month):
        trip_trace, crash_trace = figure["data"]
        assert trip_trace["y"] == [25]
        assert crash_trace["y"] == [4]
        assert crash_trace["yaxis"] == "y2"
        assert trip_trace["marker"]["color"] == COLORS["accent"]
        assert crash_trace["line"]["color"] == COLORS["crash-series"]
        assert figure["layout"]["yaxis2"]["title"]["text"] == "Crashes"
        assert (
            figure["layout"]["yaxis2"]["title"]["font"]["color"]
            == COLORS["crash-series"]
        )
    assert hour["data"][1]["x"] == [18]
    assert month["data"][1]["x"] == ["Jan 2024"]
    annual = redraw_overview(app, [JAN, FEB], [18, 19])
    assert annual["month-profile"]["figure"]["data"][1]["y"] == [4, 1]


def test_crash_layer_maps_filtered_cells_even_without_trip_starts(app):
    shown = redraw_map(app, [JAN], [18, 19], "trip_count")
    trip_trace, crashes = shown["trip-map"]["figure"]["data"]
    assert [color for _, color in trip_trace["colorscale"]] == TRIP_RAMP
    assert crashes["lat"] == [CELL_A[0], 40.7525]
    assert crashes["lon"] == [CELL_A[1], -73.9925]
    assert crashes["customdata"] == [[1, 2, 0], [1, 0, 1]]
    assert crashes["marker"]["color"] == COLORS["crash-series"]
    assert "cyclists injured" in crashes["hovertemplate"]
    assert "cyclists killed" in crashes["hovertemplate"]
    shown_legend = shown["map-legend"]["children"]
    assert shown_legend[1]["props"]["children"][1] == "Cyclist-involved crashes"
    dot = shown_legend[1]["props"]["children"][0]
    assert dot["props"]["style"]["backgroundColor"] == COLORS["crash-series"]
    assert trip_trace["showscale"] is False
    assert "coordinates: 2." in shown["map-description"]["children"]
    next_month = redraw_map(app, [FEB], [18, 19], "trip_count")
    assert next_month["trip-map"]["figure"]["data"][1]["customdata"] == [[1, 3, 0]]


def test_crash_source_requires_dashboard_month_coverage(trips, collisions):
    january = collisions.filter(pl.col("crash_date").dt.month() == 1)
    with pytest.raises(ValueError, match="missing dashboard months: 2024-02"):
        create_app(trips, january)


@pytest.mark.parametrize("kind", ["valid", "missing", "wrong_type"])
def test_crash_parquet_is_checked_by_dashboard_cli(tmp_path, trips, collisions, kind):
    from unittest.mock import patch

    from src.main import main

    trip_path = tmp_path / "dashboard.parquet"
    crash_path = tmp_path / "crashes.parquet"
    trips.write_parquet(trip_path)
    if kind == "valid":
        collisions.write_parquet(crash_path)
    if kind == "wrong_type":
        collisions.with_columns(pl.col("crash_date").cast(pl.String)).write_parquet(
            crash_path
        )

    args = ["serve", "--data", str(trip_path), "--crashes", str(crash_path)]
    with patch("src.app.dashboard.create_app") as create:
        if kind == "valid":
            main(args)
            assert create.call_args.args[1].equals(collisions)
        else:
            with pytest.raises(SystemExit) as error:
                main(args)
            assert error.value.code == 1
            create.assert_not_called()


def test_map_legend_tracks_metric_and_stays_visible_when_no_trips_match(app):
    result = redraw_map(app, [JAN], [18, 18], "trip_share")
    legend, crash_legend = result["map-legend"]["children"]
    label, ramp, ticks = legend["props"]["children"]
    assert label["props"]["children"] == "Share of mapped trips"
    assert ramp["props"]["style"]["background"].startswith("linear-gradient(to right")
    assert ticks["props"]["children"][0]["props"]["children"] == "0%"
    assert ticks["props"]["children"][-1]["props"]["children"].startswith("≥")
    assert crash_legend["props"]["children"][1] == "Cyclist-involved crashes"
