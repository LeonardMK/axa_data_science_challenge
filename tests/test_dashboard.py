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
                ("2024-06", 8, "start", 40.7225, -73.9975, 45),
                ("2024-06", 8, "start", 40.7225, -73.9925, 45),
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


def filters(months, seasons, hours, endpoint):
    return {
        "month-filter": months,
        "season-filter": seasons,
        "hour-filter": hours,
        "endpoint-filter": endpoint,
    }


def redraw_map(app, inputs, metric, layer, changed="map-metric"):
    return post_callback(
        app,
        {
            "trip-map": "figure",
            "map-heading": "children",
            "map-description": "children",
        },
        inputs | {"map-metric": metric, "map-layer": layer},
        changed,
    )


def redraw(app, months, seasons, hours, endpoint):
    inputs = filters(months, seasons, hours, endpoint)
    overview = post_callback(
        app,
        {
            "hour-profile": "figure",
            "month-profile": "figure",
            "total-trips": "children",
            "mapped-trips": "children",
            "unmapped-trips": "children",
            "selection-summary": "children",
        },
        inputs,
        "endpoint-filter",
    )
    return overview | redraw_map(
        app, inputs, "trips_per_day", "grid", "endpoint-filter"
    )


def test_dashboard_layout_and_styles_are_served(app):
    with app.server.test_client() as client:
        assert b"Citi Bike trip explorer" in client.get("/").data
        layout = client.get("/_dash-layout")
        assert layout.status_code == 200
        assert b"Hourly profile by season" in layout.data
        assert b"carto-positron" in layout.data
        assert b"Share of selected trips" in layout.data
        assert b"Heatmap" in layout.data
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
    assert start_cell["locations"] == ["40.7425,-73.9875"]
    assert end_cell["locations"] == ["40.7525,-73.9825"]
    assert end_cell["customdata"][0] == pytest.approx([93, 1.55, 93 / 180])
    assert end_cell["colorbar"] == start_cell["colorbar"]
    assert end_cell["zmin"] == start_cell["zmin"] == 0
    assert end_cell["zmax"] == start_cell["zmax"] == 1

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
    assert result["trip-map"]["figure"]["data"][0]["locations"] == []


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


def test_relative_grid_uses_all_filtered_trips_and_percent_legend(app):
    selected = filters(["2024-01", "2024-02"], ["Winter"], [8, 8], "end")
    relative = redraw_map(app, selected, "trip_share", "grid")
    absolute = redraw_map(app, selected, "trip_count", "grid")

    assert set(relative) == {"trip-map", "map-heading", "map-description"}
    (relative_cell,) = relative["trip-map"]["figure"]["data"]
    (absolute_cell,) = absolute["trip-map"]["figure"]["data"]
    assert relative_cell["type"] == absolute_cell["type"] == "choroplethmap"
    assert relative_cell["z"] == pytest.approx([(93 / 180) ** 0.4])
    assert abs(relative_cell["z"][0] - absolute_cell["z"][0]) > 0.01
    assert relative_cell["colorbar"]["ticktext"] == [
        "0%",
        "10%",
        "25%",
        "50%",
        "≥ 100%",
    ]
    assert relative_cell["customdata"] == absolute_cell["customdata"]
    assert "%{customdata[2]:.2%}" in relative_cell["hovertemplate"]
    assert (
        "all 180 selected trips, including unmapped trips"
        in relative["map-description"]["children"]
    )


def test_adjacent_grid_features_share_an_edge_without_overlap(app):
    selected = filters(["2024-06"], None, [8, 8], "start")
    result = redraw_map(app, selected, "trip_count", "grid")
    (trace,) = result["trip-map"]["figure"]["data"]

    assert trace["marker"]["line"]["width"] == 0
    west, east = [
        feature["geometry"]["coordinates"][0]
        for feature in trace["geojson"]["features"]
    ]
    assert west[1] == east[0]
    assert west[2] == east[3]
    assert west[0] == west[-1]
    assert east[0] == east[-1]


def test_heatmap_uses_selected_metric_and_preserves_view_identity(app):
    selected = filters(["2024-01", "2024-02"], ["Winter"], [8, 8], "end")
    grid = redraw_map(app, selected, "trip_share", "grid")["trip-map"]["figure"]
    heat = redraw_map(app, selected, "trip_share", "heatmap", "map-layer")
    figure = heat["trip-map"]["figure"]
    (trace,) = figure["data"]

    assert trace["type"] == "densitymap"
    assert trace["z"] == pytest.approx([93 / 180])
    assert trace["lat"] == [40.7525]
    assert trace["radius"] > 0
    assert trace["colorbar"]["ticktext"] == ["Lower", "Higher"]
    assert "Smoothed intensity varies with zoom" in heat["map-description"]["children"]
    assert grid["layout"]["map"]["uirevision"] == figure["layout"]["map"]["uirevision"]


def test_relative_color_cap_is_fixed_across_filters_and_preserves_outlier_value():
    data = pl.DataFrame(
        [
            ("2024-06", hour, "start", lat, lon, count)
            for hour in range(11)
            for lat, lon, count in [
                (40.7225, -73.9975, 10),
                (40.7225, -73.9925, 10),
                (None, None, 80),
            ]
        ]
        + [("2024-06", 11, "start", 40.7225, -73.9975, 100)],
        schema=["month", "hour", "endpoint", "lat", "lon", "trip_count"],
        orient="row",
    )
    app = create_app(data)
    ordinary = redraw_map(
        app, filters(None, None, [0, 0], "start"), "trip_share", "grid"
    )
    outlier = redraw_map(
        app, filters(None, None, [11, 11], "start"), "trip_share", "grid"
    )
    heat = redraw_map(
        app, filters(None, None, [0, 0], "start"), "trip_share", "heatmap"
    )
    (ordinary_cell,) = ordinary["trip-map"]["figure"]["data"]
    (outlier_cell,) = outlier["trip-map"]["figure"]["data"]
    (heat_trace,) = heat["trip-map"]["figure"]["data"]

    assert ordinary_cell["colorbar"] == outlier_cell["colorbar"]
    assert outlier_cell["colorbar"]["ticktext"][-1] == "≥ 10%"
    assert "The darkest color starts at 10%" in outlier["map-description"]["children"]
    assert ordinary_cell["customdata"][0][2] == pytest.approx(0.1)
    assert outlier_cell["customdata"][0][2] == 1
    assert outlier_cell["z"] == [1]
    assert heat_trace["z"] == pytest.approx([0.1, 0.1])
    assert heat_trace["zmax"] == pytest.approx(0.1)
