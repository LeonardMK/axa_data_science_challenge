"""Explore Citi Bike trips by their start location and local start time."""

from collections.abc import Sequence
from pathlib import Path

import plotly.graph_objects as go
import polars as pl
from dash import Dash, Input, Output, dcc, html

from .dashboard_map import DEFAULT_METRIC, METRIC_LABELS, color_limits, map_figure

TRIP_COLOR = "#167563"
ALL_HOURS = (0, 24)
FONT = "system-ui, -apple-system, BlinkMacSystemFont, sans-serif"
INK = "#203738"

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


def _empty_annotation(figure: go.Figure, label: str) -> None:
    figure.add_annotation(
        text=label,
        x=0.5,
        y=0.5,
        xref="paper",
        yref="paper",
        showarrow=False,
        bgcolor="#FFFFFF",
        borderpad=10,
        font={"color": INK, "family": FONT, "size": 13},
    )


def _chart(figure: go.Figure) -> go.Figure:
    figure.update_layout(
        font={"family": FONT, "size": 11, "color": INK},
        template="none",
        margin={"l": 54, "r": 14, "t": 20, "b": 38},
        showlegend=False,
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        yaxis={
            "title": "Trips",
            "gridcolor": "#DEEBE7",
            "rangemode": "tozero",
            "tickformat": ",~s",
            "fixedrange": True,
        },
        xaxis={"showgrid": False, "fixedrange": True},
    )
    return figure


def _time_counts(
    trips: pl.DataFrame, periods: pl.DataFrame, period: str
) -> pl.DataFrame:
    counts = trips.group_by(period).agg(pl.col("trip_count").sum())
    return (
        periods.join(counts, on=period, how="left")
        .with_columns(pl.col("trip_count").fill_null(0))
        .sort(period)
    )


def _hour_figure(trips: pl.DataFrame, days: int, hours: Sequence[int]) -> go.Figure:
    figure = _chart(go.Figure())
    if days and hours[0] < hours[1]:
        hour_range = pl.DataFrame(
            {"hour": pl.int_range(*hours, dtype=trips.schema["hour"], eager=True)}
        )
        counts = _time_counts(trips, hour_range, "hour")
        figure.add_trace(
            go.Scatter(
                name="Trips",
                x=counts["hour"].to_list(),
                y=counts["trip_count"].to_list(),
                mode="lines+markers",
                line={"color": TRIP_COLOR, "width": 2.5},
                marker={"color": TRIP_COLOR, "size": 5},
                hovertemplate="<b>%{x:02d}:00</b><br>%{y:,} trips<extra></extra>",
            )
        )
    figure.update_xaxes(
        range=[hours[0] - 0.5, max(hours[0], hours[1] - 1) + 0.5],
        tick0=hours[0],
        dtick=1 if hours[1] - hours[0] <= 6 else 3,
        tickformat="02d",
        title="Local start hour",
    )
    figure.update_layout(margin={"b": 50})
    _time_annotation(figure, days, hours)
    return figure


def _month_figure(
    trips: pl.DataFrame, calendar: pl.DataFrame, days: int, hours: Sequence[int]
) -> go.Figure:
    counts = _time_counts(trips, calendar, "month")
    figure = _chart(
        go.Figure(
            data=[
                go.Bar(
                    name="Trips",
                    x=counts["month_label"].to_list(),
                    y=counts["trip_count"].to_list(),
                    marker={"color": TRIP_COLOR},
                    hovertemplate="<b>%{x}</b><br>%{y:,} trips<extra></extra>",
                )
            ]
        )
    )
    figure.update_xaxes(type="category", tickangle=-35, automargin=True)
    _time_annotation(figure, days, hours)
    return figure


def _time_annotation(figure: go.Figure, days: int, hours: Sequence[int]) -> None:
    if not days:
        _empty_annotation(figure, "No months match these filters.")
    elif hours[0] == hours[1]:
        _empty_annotation(figure, "The selected time range is empty.")


def _filtered_scope(
    trips: pl.DataFrame,
    calendar: pl.DataFrame,
    months: list[str] | None,
    hours: Sequence[int],
) -> tuple[pl.DataFrame, pl.DataFrame]:
    month_values = months or calendar["month"].to_list()
    selected = calendar.filter(pl.col("month").is_in(month_values))
    in_scope = pl.col("month").is_in(month_values) & pl.col("hour").is_between(
        *hours, closed="left"
    )
    return trips.filter(in_scope), selected


def _overview_view(
    trips: pl.DataFrame, selected: pl.DataFrame, hours: Sequence[int]
) -> tuple:
    total = trips["trip_count"].sum()
    days = selected["days"].sum()
    summary = (
        f"{days:,} calendar days in the selected months"
        if days
        else "No covered months match these filters."
    )
    return (
        _hour_figure(trips, days, hours),
        _month_figure(trips, selected, days, hours),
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


def _filters(calendar: pl.DataFrame, hour_selection: str) -> html.Section:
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
                        "Start time",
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
        **{"aria-label": "Trip filters"},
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


def _map_panel(figure: go.Figure, description: str) -> html.Section:
    return html.Section(
        [
            html.Div(
                [
                    html.H2("Trips by start location", id="map-heading"),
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
                    html.P(description, id="map-description", role="status"),
                ],
                className="panel-heading map-heading",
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
    calendar: pl.DataFrame, initial_map: tuple, initial_overview: tuple
) -> html.Main:
    hourly, monthly, total, summary, hour_selection = initial_overview
    return html.Main(
        [
            html.Header(
                [
                    html.Div(
                        [
                            html.H1("Citi Bike trip explorer"),
                            html.P("New York City · Trips by local start time"),
                        ],
                        className="page-width",
                    ),
                ],
                className="page-header",
            ),
            html.Div(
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
                                        "Trips by start hour",
                                        "Total trips in the selected months.",
                                        "hour-profile",
                                        hourly,
                                    ),
                                    _chart_panel(
                                        "Trips by start month",
                                        "Total trips in the selected hours.",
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


def create_app(data: pl.DataFrame) -> Dash:
    """Create the dashboard from the prepared trip aggregates."""
    calendar = _calendar(data)
    limits = color_limits(data, calendar)
    app = Dash(
        __name__,
        title="Citi Bike trip explorer",
        assets_folder=str(Path(__file__).with_name("assets")),
        update_title=None,
    )
    app.layout = _layout(
        calendar,
        (
            map_figure(data, calendar["days"].sum(), limits, DEFAULT_METRIC),
            _unmapped_description(data),
        ),
        _overview_view(data, calendar, ALL_HOURS),
    )

    @app.callback(*OVERVIEW_OUTPUTS, *FILTER_INPUTS, prevent_initial_call=True)
    def redraw_overview(months: list[str] | None, hours: Sequence[int]) -> tuple:
        trips, selected = _filtered_scope(data, calendar, months, hours)
        return _overview_view(trips, selected, hours)

    @app.callback(
        *MAP_OUTPUTS,
        *FILTER_INPUTS,
        Input("map-metric", "value"),
        prevent_initial_call=True,
    )
    def redraw_map(
        months: list[str] | None, hours: Sequence[int], metric: str
    ) -> tuple:
        trips, selected = _filtered_scope(data, calendar, months, hours)
        return (
            map_figure(trips, selected["days"].sum(), limits, metric),
            _unmapped_description(trips),
        )

    return app
