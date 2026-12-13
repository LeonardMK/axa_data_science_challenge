import polars as pl
import pytest

from citibike.dashboard import create_app


@pytest.fixture
def app():
    return create_app(
        pl.DataFrame(
            [
                ("2024-01", 0, "start", 40.7425, -73.9875, 31),
                ("2024-01", 8, "start", 40.7425, -73.9875, 62),
                ("2024-01", 8, "start", None, None, 31),
                ("2024-02", 8, "start", 40.7425, -73.9875, 58),
                ("2024-02", 8, "start", None, None, 29),
                ("2024-06", 8, "start", 40.7225, -73.9975, 90),
                ("2024-06", 23, "start", 40.7225, -73.9975, 30),
                ("2024-01", 0, "end", 40.7525, -73.9825, 31),
                ("2024-01", 8, "end", 40.7525, -73.9825, 93),
                ("2024-02", 8, "end", None, None, 87),
                ("2024-06", 8, "end", 40.7225, -73.9975, 90),
                ("2024-06", 23, "end", 40.7225, -73.9975, 30),
            ],
            schema={
                "month": pl.String,
                "hour": pl.Int8,
                "endpoint": pl.String,
                "lat": pl.Float64,
                "lon": pl.Float64,
                "trip_count": pl.UInt64,
            },
            orient="row",
        )
    )


def redraw(app, months, seasons, hours, endpoint):
    outputs = {
        "trip-map": "figure",
        "hour-profile": "figure",
        "month-profile": "figure",
        "total-trips": "children",
        "mapped-trips": "children",
        "unmapped-trips": "children",
        "selection-summary": "children",
        "map-heading": "children",
    }
    inputs = {
        "month-filter": months,
        "season-filter": seasons,
        "hour-filter": hours,
        "endpoint-filter": endpoint,
    }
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
                "changedPropIds": ["endpoint-filter.value"],
            },
        )
    assert response.status_code == 200
    return response.get_json()["response"]


def test_dashboard_layout_and_styles_are_served(app):
    with app.server.test_client() as client:
        assert b"Citi Bike trip explorer" in client.get("/").data
        layout = client.get("/_dash-layout")
        assert layout.status_code == 200
        assert b"Hourly profile by season" in layout.data
        assert b"carto-positron" in layout.data
        assert b"331" in layout.data
        assert client.get("/assets/dashboard.css").status_code == 200


def test_intersected_filters_use_local_hours_and_keep_missing_endpoints(app):
    months = ["2024-01", "2024-02", "2024-06"]
    starts = redraw(app, months, ["Winter"], [8, 9], "start")
    ends = redraw(app, months, ["Winter"], [8, 9], "end")

    assert starts["total-trips"]["children"] == ends["total-trips"]["children"] == "180"
    assert starts["mapped-trips"]["children"] == "120"
    assert starts["unmapped-trips"]["children"] == "60"
    assert ends["mapped-trips"]["children"] == "93"
    assert ends["unmapped-trips"]["children"] == "87"
    assert ends["map-heading"]["children"] == "Trip ends by location"
    assert (
        ends["selection-summary"]["children"]
        == "60 calendar days in the selected months"
    )
    (start_cell,) = starts["trip-map"]["figure"]["data"]
    (end_cell,) = ends["trip-map"]["figure"]["data"]
    assert start_cell["lat"] == [40.7425]
    assert end_cell["lat"] == [40.7525]
    assert end_cell["customdata"] == [[93.0, 1.55]]
    assert end_cell["marker"]["sizeref"] == start_cell["marker"]["sizeref"]

    (hourly,) = ends["hour-profile"]["figure"]["data"]
    assert hourly["name"] == "Winter"
    assert hourly["x"] == [8, 9]
    assert hourly["y"] == [3.0, 0.0]
    assert hourly["customdata"] == [180, 0]
    (monthly,) = ends["month-profile"]["figure"]["data"]
    assert monthly["x"] == ["Jan 2024", "Feb 2024"]
    assert monthly["y"] == [3.0, 3.0]
    assert monthly["customdata"] == [[93, 31], [87, 29]]


def test_empty_month_intersection_is_explained(app):
    result = redraw(app, ["2024-06"], ["Winter"], [0, 23], "start")

    assert result["total-trips"]["children"] == "0"
    assert (
        result["selection-summary"]["children"]
        == "No covered months match these filters."
    )
    figure = result["hour-profile"]["figure"]
    assert figure["data"] == []
    assert (
        figure["layout"]["annotations"][0]["text"] == "No months match these filters."
    )
    assert result["month-profile"]["figure"]["data"][0]["x"] == []
    assert result["trip-map"]["figure"]["data"][0]["lat"] == []


def test_no_mappable_trips_remain_in_temporal_charts(app):
    result = redraw(app, ["2024-02"], None, [8, 8], "end")

    assert result["total-trips"]["children"] == "87"
    assert result["mapped-trips"]["children"] == "0"
    assert result["unmapped-trips"]["children"] == "87"
    figure = result["trip-map"]["figure"]
    assert (
        figure["layout"]["annotations"][0]["text"]
        == "No mappable trips for this selection."
    )
    assert result["hour-profile"]["figure"]["data"][0]["y"] == [3.0]
