"""Explore Citi Bike trips by their start location and local start time."""

from collections.abc import Sequence
from pathlib import Path

import plotly.graph_objects as go
import polars as pl
from dash import Dash, Input, Output, dcc, html

from .brand import COLORS, palette_style
from .charts import hour_figure, month_figure
from .crash_overlay import CRASH_LABELS, crash_cells, prepare_crashes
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
    month_values = calendar["month"].to_list() if months is None else months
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
    crashes: pl.DataFrame,
) -> tuple:
    total = trips["trip_count"].sum()
    days = selected["days"].sum()
    summary = (
        f"{days:,} calendar days in the selected months"
        if days
        else "No months selected."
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


def _month_control(calendar: pl.DataFrame) -> html.Div:
    options = calendar.select(
        pl.col("month_label").alias("label"), pl.col("month").alias("value")
    ).to_dicts()
    return html.Div(
        [
            html.Div(
                [
                    html.Label(
                        "Months", htmlFor="month-filter", className="control-label"
                    ),
                    html.Button(
                        "Reset to all months",
                        id="reset-months",
                        className="reset-months",
                        n_clicks=0,
                        type="button",
                    ),
                ],
                className="month-control-heading",
            ),
            dcc.Dropdown(
                id="month-filter",
                options=options,
                value=calendar["month"].to_list(),
                multi=True,
                clearable=True,
                searchable=True,
                closeOnSelect=False,
                placeholder="No months selected",
                labels={"selected_count": "{num_selected} months selected"},
            ),
        ],
        className="filter-control",
    )


def _filters(calendar: pl.DataFrame, hour_selection: str) -> html.Section:
    return html.Section(
        [
            _month_control(calendar),
            html.Div(
                [
                    html.Label(
                        "Local time",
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


def _map_panel(figure: go.Figure, description: str, legend: list) -> html.Section:
    return html.Section(
        [
            html.Div(
                [
                    html.H2(
                        "Trips and crashes by location",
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
                    html.P(
                        "Each trip appears in the cell where it started. "
                        "NYC map bounds are fixed at every zoom level."
                    ),
                    html.P(
                        "Circle size shows crash count. Hover over a marker to see crash counts and cyclist injuries and fatalities."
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
) -> html.Main:
    explorer = _explorer(calendar, initial_map, initial_overview)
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
            explorer,
        ]
    )


def _explorer(calendar, initial_map, initial_overview):
    hourly, monthly, total, summary, hour_selection = initial_overview
    return html.Div(
        [
            _filters(calendar, hour_selection),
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
                    _map_panel(*initial_map),
                    html.Div(
                        [
                            _chart_panel(
                                "Trips and crashes by local hour",
                                "Trip start time and reported crash time.",
                                "hour-profile",
                                hourly,
                            ),
                            _chart_panel(
                                "Trips and crashes by month",
                                "Trip starts and reported crashes in the selected hours.",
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
    )


def _map_legend(figure: go.Figure) -> list:
    trip_trace = figure.data[0]
    scale = trip_trace.colorbar
    gradient = ", ".join(
        f"{color} {offset:.2%}" for offset, color in trip_trace.colorscale
    )
    return [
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
        ),
    ]


def _map_view(
    trips: pl.DataFrame,
    days: int,
    limits: dict[str, float],
    metric: str,
    crashes: pl.DataFrame,
) -> tuple:
    description = _unmapped_description(trips)
    unmapped = crashes.filter(pl.col("coordinate_status") != "mapped").height
    description += f" Crashes omitted from the map for invalid or missing coordinates: {unmapped:,}."
    figure = map_figure(trips, days, limits, metric, crashes=crash_cells(crashes))
    legend = _map_legend(figure)
    figure.data[0].showscale = False
    return figure, description, legend


def _register_map(app, data, calendar, limits, crashes):
    @app.callback(
        *MAP_OUTPUTS,
        *FILTER_INPUTS,
        Input("map-metric", "value"),
        prevent_initial_call=True,
    )
    def redraw_map(months, hours, metric):
        trips, selected = _filtered_scope(data, calendar, months, hours)
        filtered = _filter_time(crashes, selected, hours)
        return _map_view(
            trips,
            selected["days"].sum(),
            limits,
            metric,
            filtered,
        )


def create_app(data: pl.DataFrame, collisions: pl.DataFrame, report_path: Path | None = None) -> Dash:
    """Create the dashboard from the trip aggregates and NYPD collisions."""
    calendar = _calendar(data)
    limits = color_limits(data, calendar)
    crashes = prepare_crashes(collisions, calendar["month"].to_list())
    app = Dash(
        __name__,
        title=f"{APP_NAME} | Citi Bike trip explorer",
        assets_folder=str(Path(__file__).with_name("assets")),
        update_title=None,
    )
    app.index_string = app.index_string.replace(
        "{%css%}", "{%css%}\n" + palette_style(), 1
    )
    panels = (
        calendar,
        _map_view(
            data,
            calendar["days"].sum(),
            limits,
            DEFAULT_METRIC,
            crashes,
        ),
        _overview_view(data, calendar, ALL_HOURS, crashes),
    )

    @app.callback(*OVERVIEW_OUTPUTS, *FILTER_INPUTS, prevent_initial_call=True)
    def redraw_overview(months: list[str] | None, hours: Sequence[int]) -> tuple:
        trips, selected = _filtered_scope(data, calendar, months, hours)
        filtered = _filter_time(crashes, selected, hours)
        return _overview_view(trips, selected, hours, filtered)

    @app.callback(
        Output("month-filter", "value"),
        Input("reset-months", "n_clicks"),
        prevent_initial_call=True,
    )
    def reset_months(_):
        return calendar["month"].to_list()

    if report_path is not None:
        from .evidence import load_reports
        from .insurance import integrate
        reports = load_reports(report_path, calendar["month"].to_list())
        integrate(app, data, crashes, reports, _explorer(*panels))
    else:
        app.layout = _layout(*panels)
    _register_map(app, data, calendar, limits, crashes)
    return app
