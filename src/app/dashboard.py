"""Explore Citi Bike trips by their start location and local start time."""

from collections.abc import Sequence
from pathlib import Path

import plotly.graph_objects as go
import polars as pl
from dash import Dash, Input, Output, ctx, dcc, html, no_update

from .brand import COLORS, palette_style
from .charts import hour_figure, month_figure
from .crash_overlay import (
    CRASH_LABELS,
    CRASH_MEASURES,
    crash_cells,
    crash_totals,
    prepare_crashes,
)
from .map import DEFAULT_METRIC, METRIC_LABELS, color_limits, map_figure

APP_NAME = "Bike Share Cover"
ALL_HOURS = (0, 24)

FILTER_INPUTS = (
    Input("month-filter", "value"),
    Input("hour-filter", "value"),
)
OVERVIEW_OUTPUTS = (
    Output("hour-profile", "figure"),
    Output("month-profile", "figure"),
    Output("total-trips", "children"),
    Output("selection-summary", "children"),
    Output("hour-selection", "children"),
)
MAP_OUTPUTS = (
    Output("trip-map", "figure"),
    Output("map-description", "children"),
    Output("map-legend", "children"),
)


def _calendar(data: pl.DataFrame) -> pl.DataFrame:
    first_day = pl.concat_str("month", pl.lit("-01")).str.to_date(
        format="%Y-%m-%d", strict=True, exact=True
    )
    return (
        data.select("month")
        .unique()
        .sort("month")
        .with_columns(
            first_day.dt.month_end().dt.day().alias("days"),
            first_day.dt.strftime("%b %Y").alias("month_label"),
        )
    )


def _filtered_scope(
    trips: pl.DataFrame,
    calendar: pl.DataFrame,
    months: list[str] | None,
    hours: Sequence[int],
) -> tuple[pl.DataFrame, pl.DataFrame]:
    month_values = months or calendar["month"].to_list()
    selected = calendar.filter(pl.col("month").is_in(month_values))
    return _filter_time(trips, selected, hours), selected


def _filter_time(
    data: pl.DataFrame, calendar: pl.DataFrame, hours: Sequence[int]
) -> pl.DataFrame:
    return data.filter(
        pl.col("month").is_in(calendar["month"].to_list())
        & pl.col("hour").is_between(*hours, closed="left")
    )


def _overview_view(
    trips: pl.DataFrame,
    selected: pl.DataFrame,
    hours: Sequence[int],
    crashes: pl.DataFrame | None,
) -> tuple:
    total = trips["trip_count"].sum()
    days = selected["days"].sum()
    summary = (
        f"{days:,} calendar days in the selected months"
        if days
        else "No covered months match these filters."
    )
    return (
        hour_figure(trips, days, hours, crashes),
        month_figure(trips, selected, days, hours, crashes),
        f"{total:,}",
        summary,
        f"{hours[0]:02d}:00–{hours[1]:02d}:00 ({hours[1]:02d}:00 excluded)",
    )


def _unmapped_description(trips: pl.DataFrame) -> str:
    missing, outside = trips.select(
        pl.col("trip_count")
        .filter(pl.col("coordinate_status") == "missing")
        .sum()
        .alias("missing"),
        pl.col("trip_count")
        .filter(pl.col("coordinate_status") == "outside")
        .sum()
        .alias("outside"),
    ).row(0)
    description = f"Missing start coordinates for {missing:,} trips."
    if outside:
        description += (
            f" Start coordinates outside NYC map bounds for {outside:,} trips."
        )
    return description


def _dropdown(
    label: str, control_id: str, options: list[dict], placeholder: str
) -> html.Div:
    return html.Div(
        [
            html.Label(label, htmlFor=control_id, className="control-label"),
            dcc.Dropdown(
                id=control_id,
                options=options,
                value=[],
                multi=True,
                clearable=True,
                searchable=True,
                placeholder=placeholder,
            ),
        ],
        className="filter-control",
    )


def _filters(
    calendar: pl.DataFrame, hour_selection: str, has_crashes: bool
) -> html.Section:
    return html.Section(
        [
            _dropdown(
                "Months",
                "month-filter",
                calendar.select(
                    pl.col("month_label").alias("label"), pl.col("month").alias("value")
                ).to_dicts(),
                "All months",
            ),
            html.Div(
                [
                    html.Label(
                        "Local time" if has_crashes else "Start time",
                        htmlFor="hour-filter",
                        className="control-label",
                    ),
                    html.P(
                        hour_selection,
                        id="hour-selection",
                        role="status",
                    ),
                    dcc.RangeSlider(
                        id="hour-filter",
                        min=0,
                        max=24,
                        step=1,
                        marks={
                            0: "00:00",
                            6: "06:00",
                            12: "12:00",
                            18: "18:00",
                            24: "24:00",
                        },
                        value=list(ALL_HOURS),
                        allowCross=False,
                        updatemode="mouseup",
                        tooltip={"placement": "bottom", "always_visible": False},
                    ),
                ],
                className="filter-control hour-control",
            ),
        ],
        className="filters",
        **{"aria-label": "Dashboard filters"},
    )


def _metric(label: str, element_id: str, value: str) -> html.Div:
    return html.Div(
        [html.Dt(label), html.Dd(value, id=element_id)],
        className="metric",
    )


def _graph(
    element_id: str, figure: go.Figure, size_class: str, *, scroll_zoom: bool
) -> html.Div:
    return html.Div(
        dcc.Graph(
            id=element_id,
            figure=figure,
            config={"displayModeBar": False, "scrollZoom": scroll_zoom},
            responsive=True,
            className="plot",
        ),
        className=f"plot-frame {size_class}",
    )


def _crash_details_values(
    crashes: pl.DataFrame, selected_cell: list[float] | None
) -> tuple:
    if selected_cell is None:
        return (
            *crash_totals(crashes),
            "All locations in the current time selection",
            True,
        )
    lat, lon = selected_cell
    cell = crashes.filter((pl.col("lat") == lat) & (pl.col("lon") == lon))
    return (*crash_totals(cell), f"Selected cell at {lat:.4f}, {lon:.4f}", False)


def _crash_details(crashes: pl.DataFrame) -> html.Section:
    *counts, scope, clear_disabled = _crash_details_values(crashes, None)
    return html.Section(
        [
            dcc.Store(id="selected-crash-cell", storage_type="memory"),
            html.H3("Crash details", id="crash-details-heading"),
            html.P(scope, id="crash-scope", role="status"),
            html.Dl(
                [
                    _metric(label, measure, count)
                    for label, measure, count in zip(
                        CRASH_LABELS, CRASH_MEASURES, counts, strict=True
                    )
                ],
                className="metrics",
                **{"aria-live": "polite"},
            ),
            html.Button(
                "Clear map selection",
                id="clear-crash-cell",
                type="button",
                disabled=clear_disabled,
            ),
        ],
        className="crash-details",
        **{"aria-labelledby": "crash-details-heading"},
    )


def _crash_layer_control() -> dcc.Checklist:
    return dcc.Checklist(
        id="show-crashes",
        options=[{"label": "Show cyclist-involved crashes", "value": "crashes"}],
        value=["crashes"],
        className="crash-layer-control",
    )


def _map_panel(
    figure: go.Figure, description: str, legend: list, crashes: pl.DataFrame | None
) -> html.Section:
    return html.Section(
        [
            html.Div(
                [
                    html.H2(
                        "Trips and crashes by location"
                        if crashes is not None
                        else "Trips by start location",
                        id="map-heading",
                    ),
                    html.Div(
                        [
                            html.Label(
                                "Color by",
                                htmlFor="map-metric",
                                className="control-label",
                            ),
                            dcc.Dropdown(
                                id="map-metric",
                                options=[
                                    {"label": label, "value": value}
                                    for value, label in METRIC_LABELS.items()
                                ],
                                value=DEFAULT_METRIC,
                                multi=False,
                                clearable=False,
                                searchable=False,
                            ),
                        ],
                        className="filter-control map-metric-control",
                    ),
                    *([_crash_layer_control()] if crashes is not None else []),
                    html.P(
                        "Each trip appears in the cell where it started. "
                        "NYC map bounds are fixed at every zoom level."
                    ),
                    *(
                        [
                            html.P(
                                "Circle size shows crash count. Zoom in to distinguish nearby cells and select one for crash details."
                            )
                        ]
                        if crashes is not None
                        else []
                    ),
                    html.P(description, id="map-description", role="status"),
                ],
                className="panel-heading map-heading",
            ),
            html.Div(
                legend,
                id="map-legend",
                className="map-legend",
                role="group",
                **{"aria-label": "Map legend"},
            ),
            _graph("trip-map", figure, "map-graph", scroll_zoom=True),
            *([_crash_details(crashes)] if crashes is not None else []),
        ],
        className="panel map-panel",
        **{"aria-labelledby": "map-heading"},
    )


def _chart_panel(
    title: str, description: str, element_id: str, figure: go.Figure
) -> html.Section:
    heading_id = f"{element_id}-heading"
    return html.Section(
        [
            html.Div(
                [html.H2(title, id=heading_id), html.P(description)],
                className="panel-heading",
            ),
            _graph(element_id, figure, "temporal-graph", scroll_zoom=False),
        ],
        className="panel",
        **{"aria-labelledby": heading_id},
    )


def _layout(
    calendar: pl.DataFrame,
    initial_map: tuple,
    initial_overview: tuple,
    crashes: pl.DataFrame | None,
) -> html.Main:
    hourly, monthly, total, summary, hour_selection = initial_overview
    has_crashes = crashes is not None
    return html.Main(
        [
            html.Header(
                [
                    html.Div(
                        [
                            html.P(APP_NAME, className="app-name"),
                            html.H1("Citi Bike trip explorer"),
                            html.P(
                                "New York City · Trips by local start time",
                                className="page-subtitle",
                            ),
                        ],
                        className="page-width",
                    ),
                ],
                className="page-header",
            ),
            html.Div(
                [
                    _filters(calendar, hour_selection, has_crashes),
                    html.Div(
                        [
                            html.Dl(
                                [
                                    _metric("Total trips", "total-trips", total),
                                ],
                                className="metrics",
                            ),
                            html.P(summary, id="selection-summary", role="status"),
                        ],
                        className="overview",
                    ),
                    html.Div(
                        [
                            _map_panel(*initial_map, crashes),
                            html.Div(
                                [
                                    _chart_panel(
                                        "Trips and crashes by local hour"
                                        if has_crashes
                                        else "Trips by start hour",
                                        "Trip start time and reported crash time."
                                        if has_crashes
                                        else "Total trips in the selected months.",
                                        "hour-profile",
                                        hourly,
                                    ),
                                    _chart_panel(
                                        "Trips and crashes by month"
                                        if has_crashes
                                        else "Trips by start month",
                                        "Trip starts and reported crashes in the selected hours."
                                        if has_crashes
                                        else "Total trips in the selected hours.",
                                        "month-profile",
                                        monthly,
                                    ),
                                ],
                                className="temporal-panels",
                            ),
                        ],
                        className="analysis-grid",
                    ),
                ],
                className="page-width page-body",
            ),
        ]
    )


def _map_legend(figure: go.Figure, show_crashes: bool) -> list:
    trip_trace = figure.data[0]
    scale = trip_trace.colorbar
    gradient = ", ".join(
        f"{color} {offset:.2%}" for offset, color in trip_trace.colorscale
    )
    entries = [
        html.Div(
            [
                html.Span(scale.title.text, className="map-legend-label"),
                html.Div(
                    className="map-legend-ramp",
                    style={"background": f"linear-gradient(to right, {gradient})"},
                    **{"aria-hidden": "true"},
                ),
                html.Div(
                    [
                        html.Span(label, style={"left": f"{position:.2%}"})
                        for position, label in zip(
                            scale.tickvals, scale.ticktext, strict=True
                        )
                    ],
                    className="map-legend-ticks",
                ),
            ],
            className="map-legend-scale",
        ),
    ]
    if show_crashes:
        entries.append(
            html.Div(
                [
                    html.Span(
                        className="map-legend-dot",
                        style={"backgroundColor": COLORS["crash-series"]},
                        **{"aria-hidden": "true"},
                    ),
                    CRASH_LABELS[0],
                ],
                className="map-legend-crashes",
            )
        )
    return entries


def _map_view(
    trips: pl.DataFrame,
    days: int,
    limits: dict[str, float],
    metric: str,
    crashes: pl.DataFrame | None,
    *,
    show_crashes: bool,
    selected_cell: list[float] | None,
) -> tuple:
    description = _unmapped_description(trips)
    cells = None
    if crashes is not None:
        unmapped = crashes.filter(pl.col("coordinate_status") != "mapped").height
        description += f" Crashes omitted from the map for invalid or missing coordinates: {unmapped:,}."
        if show_crashes:
            cells = crash_cells(crashes)
    figure = map_figure(
        trips, days, limits, metric, crashes=cells, selected_cell=selected_cell
    )
    legend = _map_legend(figure, crashes is not None and show_crashes)
    figure.data[0].showscale = False
    return figure, description, legend


def _click_cell(click: dict | None) -> list[float] | None:
    match (click or {}).get("points"):
        case [{"location": str(location)}, *_]:
            return [float(value) for value in location.split(",")]
        case [{"lat": lat, "lon": lon}, *_]:
            return [lat, lon]
        case _:
            return None


def _register_crash_details(
    app: Dash, crashes: pl.DataFrame, calendar: pl.DataFrame
) -> None:
    @app.callback(
        Output("selected-crash-cell", "data"),
        Input("trip-map", "clickData"),
        Input("clear-crash-cell", "n_clicks"),
        prevent_initial_call=True,
    )
    def select_cell(click: dict | None, _clear: int | None):
        if ctx.triggered_id == "clear-crash-cell":
            return None
        cell = _click_cell(click)
        return cell if cell is not None else no_update

    @app.callback(
        *(Output(measure, "children") for measure in CRASH_MEASURES),
        Output("crash-scope", "children"),
        Output("clear-crash-cell", "disabled"),
        *FILTER_INPUTS,
        Input("selected-crash-cell", "data"),
        prevent_initial_call=True,
    )
    def redraw_details(
        months: list[str] | None, hours: Sequence[int], cell: list[float] | None
    ):
        filtered, _ = _filtered_scope(crashes, calendar, months, hours)
        return _crash_details_values(filtered, cell)


def _register_map(app, data, calendar, limits, crashes):
    inputs = [*MAP_OUTPUTS, *FILTER_INPUTS, Input("map-metric", "value")]
    if crashes is not None:
        inputs.extend(
            (Input("show-crashes", "value"), Input("selected-crash-cell", "data"))
        )

    @app.callback(*inputs, prevent_initial_call=True)
    def redraw_map(months, hours, metric, layers=None, cell=None):
        trips, selected = _filtered_scope(data, calendar, months, hours)
        filtered = None if crashes is None else _filter_time(crashes, selected, hours)
        return _map_view(
            trips,
            selected["days"].sum(),
            limits,
            metric,
            filtered,
            show_crashes="crashes" in (layers or []),
            selected_cell=cell,
        )


def create_app(data: pl.DataFrame, collisions: pl.DataFrame | None = None) -> Dash:
    """Create the dashboard from the trip aggregates and optional NYPD collisions."""
    calendar = _calendar(data)
    limits = color_limits(data, calendar)
    crashes = (
        None
        if collisions is None
        else prepare_crashes(collisions, calendar["month"].to_list())
    )
    app = Dash(
        __name__,
        title=f"{APP_NAME} | Citi Bike trip explorer",
        assets_folder=str(Path(__file__).with_name("assets")),
        update_title=None,
    )
    app.index_string = app.index_string.replace(
        "{%css%}", "{%css%}\n" + palette_style(), 1
    )
    app.layout = _layout(
        calendar,
        _map_view(
            data,
            calendar["days"].sum(),
            limits,
            DEFAULT_METRIC,
            crashes,
            show_crashes=True,
            selected_cell=None,
        ),
        _overview_view(data, calendar, ALL_HOURS, crashes),
        crashes,
    )

    @app.callback(*OVERVIEW_OUTPUTS, *FILTER_INPUTS, prevent_initial_call=True)
    def redraw_overview(months: list[str] | None, hours: Sequence[int]) -> tuple:
        trips, selected = _filtered_scope(data, calendar, months, hours)
        filtered = None if crashes is None else _filter_time(crashes, selected, hours)
        return _overview_view(trips, selected, hours, filtered)

    _register_map(app, data, calendar, limits, crashes)
    if crashes is not None:
        _register_crash_details(app, crashes, calendar)
    return app
