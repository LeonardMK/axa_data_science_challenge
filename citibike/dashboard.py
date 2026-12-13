"""Explore Citi Bike departures and arrivals by location and local time."""

from collections.abc import Sequence
from pathlib import Path

import plotly.graph_objects as go
import polars as pl
from dash import Dash, Input, Output, dcc, html

from .dashboard_map import DEFAULT_METRIC, METRIC_LABELS, color_limits, map_figure

ENDPOINT_LABELS = {"start": "Starts", "end": "Ends"}
ENDPOINT_COLORS = {"start": "#167563", "end": "#3762A3"}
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
    Output("total-points", "children"),
    Output("mapped-points", "children"),
    Output("unmapped-points", "children"),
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


def _chart(figure: go.Figure, y_title: str) -> go.Figure:
    figure.update_layout(
        font={"family": FONT, "size": 11, "color": INK},
        template="none",
        margin={"l": 54, "r": 14, "t": 44, "b": 38},
        showlegend=True,
        legend={"orientation": "h", "x": 0, "y": 1.1, "yanchor": "bottom"},
        paper_bgcolor="#FFFFFF",
        plot_bgcolor="#FFFFFF",
        yaxis={
            "title": y_title,
            "gridcolor": "#DEEBE7",
            "rangemode": "tozero",
            "tickformat": ",~s",
            "fixedrange": True,
        },
        xaxis={"showgrid": False, "fixedrange": True},
    )
    return figure


def _time_counts(
    points: pl.DataFrame, periods: pl.DataFrame, period: str
) -> pl.DataFrame:
    endpoints = pl.DataFrame({"endpoint": list(ENDPOINT_LABELS)})
    counts = points.group_by(period, "endpoint").agg(pl.col("trip_count").sum())
    return (
        periods.join(endpoints, how="cross")
        .join(counts, on=[period, "endpoint"], how="left")
        .with_columns(pl.col("trip_count").fill_null(0))
        .with_columns((pl.col("trip_count") / pl.col("days")).alias("points_per_day"))
        .sort(period)
    )


def _hour_trace(counts: pl.DataFrame, endpoint: str) -> go.Scatter:
    color = ENDPOINT_COLORS[endpoint]
    return go.Scatter(
        name=ENDPOINT_LABELS[endpoint],
        x=counts["hour"].to_list(),
        y=counts["points_per_day"].to_list(),
        customdata=counts["trip_count"].to_list(),
        mode="lines+markers",
        line={"color": color, "width": 2.5},
        marker={"color": color, "size": 5},
        hovertemplate=(
            "<b>%{fullData.name} · %{x:02d}:00</b><br>"
            "%{y:,.1f} points per day<br>%{customdata:,} points<extra></extra>"
        ),
    )


def _hour_figure(points: pl.DataFrame, days: int, hours: Sequence[int]) -> go.Figure:
    figure = _chart(go.Figure(), "Points/day")
    hour_range = pl.DataFrame(
        {"hour": pl.int_range(*hours, dtype=points.schema["hour"], eager=True)}
    ).with_columns(pl.lit(days).alias("days"))
    if days and hours[0] < hours[1]:
        counts = _time_counts(points, hour_range, "hour")
        for endpoint in ENDPOINT_LABELS:
            figure.add_trace(
                _hour_trace(counts.filter(pl.col("endpoint") == endpoint), endpoint)
            )
    figure.update_xaxes(
        range=[hours[0] - 0.5, max(hours[0], hours[1] - 1) + 0.5],
        tick0=hours[0],
        dtick=1 if hours[1] - hours[0] <= 6 else 3,
        tickformat="02d",
        title="Local hour",
    )
    figure.update_layout(margin={"b": 50})
    _time_annotation(figure, days, hours)
    return figure


def _month_trace(counts: pl.DataFrame, endpoint: str) -> go.Bar:
    return go.Bar(
        name=ENDPOINT_LABELS[endpoint],
        x=counts["month_label"].to_list(),
        y=counts["points_per_day"].to_list(),
        customdata=counts.select("trip_count", "days").rows(),
        marker={"color": ENDPOINT_COLORS[endpoint]},
        hovertemplate=(
            "<b>%{fullData.name} · %{x}</b><br>%{y:,.1f} points per day<br>"
            "%{customdata[0]:,} points across %{customdata[1]} days<extra></extra>"
        ),
    )


def _month_figure(
    points: pl.DataFrame, calendar: pl.DataFrame, days: int, hours: Sequence[int]
) -> go.Figure:
    figure = _chart(go.Figure(), "Points/day")
    counts = _time_counts(points, calendar, "month")
    for endpoint in ENDPOINT_LABELS:
        figure.add_trace(
            _month_trace(counts.filter(pl.col("endpoint") == endpoint), endpoint)
        )
    figure.update_xaxes(type="category", tickangle=-35, automargin=True)
    figure.update_layout(barmode="group")
    _time_annotation(figure, days, hours)
    return figure


def _time_annotation(figure: go.Figure, days: int, hours: Sequence[int]) -> None:
    if not days:
        _empty_annotation(figure, "No months match these filters.")
    elif hours[0] == hours[1]:
        _empty_annotation(figure, "The selected time range is empty.")


def _filtered_scope(
    points: pl.DataFrame,
    corrections: pl.DataFrame,
    calendar: pl.DataFrame,
    months: list[str] | None,
    hours: Sequence[int],
) -> tuple[pl.DataFrame, pl.DataFrame, pl.DataFrame]:
    month_values = months or calendar["month"].to_list()
    selected = calendar.filter(pl.col("month").is_in(month_values))
    in_scope = pl.col("month").is_in(month_values) & pl.col("hour").is_between(
        *hours, closed="left"
    )
    end_in_scope = pl.col("end_month").is_in(month_values) & pl.col(
        "end_hour"
    ).is_between(*hours, closed="left")
    return points.filter(in_scope), corrections.filter(in_scope, end_in_scope), selected


def _overview_view(
    points: pl.DataFrame, selected: pl.DataFrame, hours: Sequence[int]
) -> tuple:
    total, mapped, unmapped = points.select(
        pl.col("trip_count").sum().alias("total"),
        pl.col("trip_count")
        .filter(pl.col("coordinate_status") == "mapped")
        .sum()
        .alias("mapped"),
        pl.col("trip_count")
        .filter(pl.col("coordinate_status") != "mapped")
        .sum()
        .alias("unmapped"),
    ).row(0)
    days = selected["days"].sum()
    summary = (
        f"{days:,} calendar days in the selected months"
        if days
        else "No covered months match these filters."
    )
    return (
        _hour_figure(points, days, hours),
        _month_figure(points, selected, days, hours),
        f"{total:,}",
        f"{mapped:,}",
        f"{unmapped:,}",
        summary,
        f"{hours[0]:02d}:00–{hours[1]:02d}:00 ({hours[1]:02d}:00 excluded)",
    )


def _unmapped_description(points: pl.DataFrame) -> str:
    counts = points.select(
        *(
            pl.col("trip_count")
            .filter(
                pl.col("coordinate_status") == status, pl.col("endpoint") == endpoint
            )
            .sum()
            .alias(f"{status}_{endpoint}")
            for status in ("missing", "outside")
            for endpoint in ENDPOINT_LABELS
        )
    ).row(0, named=True)
    description = (
        f"Missing coordinates for {counts['missing_start']:,} starts and "
        f"{counts['missing_end']:,} ends."
    )
    if counts["outside_start"] or counts["outside_end"]:
        description += (
            f" Outside NYC map bounds for {counts['outside_start']:,} starts and "
            f"{counts['outside_end']:,} ends."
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
                        "Time of day",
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
        **{"aria-label": "Activity filters"},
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
                    html.H2("Citi Bike activity by location", id="map-heading"),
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
                        "The grid counts each ride once per cell, even when both selected points share it. "
                        "A valid start or end can appear on its own. "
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
    hourly, monthly, total, mapped, unmapped, summary, hour_selection = initial_overview
    return html.Main(
        [
            html.Header(
                [
                    html.Div(
                        [
                            html.H1("Citi Bike trip explorer"),
                            html.P(
                                "New York City · Trip starts and ends in local time"
                            ),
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
                                    _metric("Total points", "total-points", total),
                                    _metric("Mapped points", "mapped-points", mapped),
                                    _metric(
                                        "Unmapped points", "unmapped-points", unmapped
                                    ),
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
                                        "Hourly starts and ends",
                                        "Average per day in the selected months.",
                                        "hour-profile",
                                        hourly,
                                    ),
                                    _chart_panel(
                                        "Monthly starts and ends",
                                        "Starts and ends in the selected hours per calendar day.",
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
    points = data.filter(pl.col("endpoint").is_in(list(ENDPOINT_LABELS)))
    corrections = data.filter(pl.col("endpoint") == "same_cell")
    calendar = _calendar(points)
    limits = color_limits(points, calendar)
    app = Dash(
        __name__,
        title="Citi Bike trip explorer",
        assets_folder=str(Path(__file__).with_name("assets")),
        update_title=None,
    )
    app.layout = _layout(
        calendar,
        (
            map_figure(
                points, corrections, calendar["days"].sum(), limits, DEFAULT_METRIC
            ),
            _unmapped_description(points),
        ),
        _overview_view(points, calendar, ALL_HOURS),
    )

    @app.callback(*OVERVIEW_OUTPUTS, *FILTER_INPUTS, prevent_initial_call=True)
    def redraw_overview(months: list[str] | None, hours: Sequence[int]) -> tuple:
        selected_points, _, selected = _filtered_scope(
            points, corrections, calendar, months, hours
        )
        return _overview_view(selected_points, selected, hours)

    @app.callback(
        *MAP_OUTPUTS,
        *FILTER_INPUTS,
        Input("map-metric", "value"),
        prevent_initial_call=True,
    )
    def redraw_map(
        months: list[str] | None, hours: Sequence[int], metric: str
    ) -> tuple:
        selected_points, overlaps, selected = _filtered_scope(
            points, corrections, calendar, months, hours
        )
        return (
            map_figure(
                selected_points, overlaps, selected["days"].sum(), limits, metric
            ),
            _unmapped_description(selected_points),
        )

    return app
