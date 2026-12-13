"""Explore Citi Bike trip volume by location, season, and local start hour."""

from collections.abc import Sequence
from pathlib import Path

import plotly.graph_objects as go
import polars as pl
from dash import Dash, Input, Output, dcc, html

from .dashboard_map import (
    DEFAULT_METRIC,
    METRIC_LABELS,
    color_limits,
    coordinate_present,
    map_view,
)

SEASON_BY_MONTH = {
    1: "Winter",
    2: "Winter",
    3: "Spring",
    4: "Spring",
    5: "Spring",
    6: "Summer",
    7: "Summer",
    8: "Summer",
    9: "Fall",
    10: "Fall",
    11: "Fall",
    12: "Winter",
}
SEASON_COLORS = {
    "Winter": "#3762A3",
    "Spring": "#167563",
    "Summer": "#A34822",
    "Fall": "#784692",
}
SEASON_LABELS = {
    "Winter": "Winter · Dec–Feb",
    "Spring": "Spring · Mar–May",
    "Summer": "Summer · Jun–Aug",
    "Fall": "Fall · Sep–Nov",
}
ALL_HOURS = (0, 23)
FONT = "system-ui, -apple-system, BlinkMacSystemFont, sans-serif"
INK = "#203738"

FILTER_INPUTS = (
    Input("month-filter", "value"),
    Input("season-filter", "value"),
    Input("hour-filter", "value"),
    Input("endpoint-filter", "value"),
)
OVERVIEW_OUTPUTS = (
    Output("hour-profile", "figure"),
    Output("month-profile", "figure"),
    Output("total-trips", "children"),
    Output("mapped-trips", "children"),
    Output("unmapped-trips", "children"),
    Output("selection-summary", "children"),
)
MAP_OUTPUTS = (
    Output("trip-map", "figure"),
    Output("map-heading", "children"),
    Output("map-description", "children"),
)
DEFAULT_LAYER = "grid"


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
            first_day.dt.month()
            .replace_strict(SEASON_BY_MONTH, return_dtype=pl.String)
            .alias("season"),
        )
    )


def _selected_calendar(
    calendar: pl.DataFrame, months: list[str] | None, seasons: list[str] | None
) -> pl.DataFrame:
    return calendar.filter(
        pl.col("month").is_in(months or calendar["month"].to_list()),
        pl.col("season").is_in(seasons or list(SEASON_COLORS)),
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
        margin={"l": 54, "r": 14, "t": 12, "b": 38},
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


def _hour_counts(
    trips: pl.DataFrame, calendar: pl.DataFrame, hours: Sequence[int]
) -> pl.DataFrame:
    days = calendar.group_by("season").agg(pl.col("days").sum())
    hour_range = pl.DataFrame(
        {"hour": pl.int_range(hours[0], hours[1] + 1, dtype=pl.Int64, eager=True)}
    )
    counts = (
        trips.group_by("season", "hour")
        .agg(pl.col("trip_count").sum())
        .with_columns(pl.col("hour").cast(pl.Int64))
    )
    return (
        days.join(hour_range, how="cross")
        .join(counts, on=["season", "hour"], how="left")
        .with_columns(pl.col("trip_count").fill_null(0))
        .with_columns((pl.col("trip_count") / pl.col("days")).alias("trips_per_day"))
        .sort("hour")
    )


def _hour_trace(counts: pl.DataFrame, season: str, color: str) -> go.Scatter:
    return go.Scatter(
        name=season,
        x=counts["hour"].to_list(),
        y=counts["trips_per_day"].to_list(),
        customdata=counts["trip_count"].to_list(),
        mode="lines+markers",
        line={"color": color, "width": 2.5},
        marker={"color": color, "size": 5},
        hovertemplate=(
            "<b>%{fullData.name} · %{x:02d}:00</b><br>"
            "%{y:,.1f} trips per day<br>%{customdata:,} trips<extra></extra>"
        ),
    )


def _hour_figure(
    trips: pl.DataFrame, calendar: pl.DataFrame, hours: Sequence[int]
) -> go.Figure:
    figure = _chart(go.Figure(), "Trips/day")
    counts = _hour_counts(trips, calendar, hours)
    series = counts.partition_by("season", as_dict=True)
    for season, color in SEASON_COLORS.items():
        if (season,) in series:
            figure.add_trace(_hour_trace(series[(season,)], season, color))
    figure.update_xaxes(
        range=[hours[0] - 0.5, hours[1] + 0.5],
        tick0=hours[0],
        dtick=1 if hours[1] - hours[0] <= 6 else 3,
        tickformat="02d",
        title="Local start hour",
    )
    figure.update_layout(
        showlegend=True,
        legend={"orientation": "h", "x": 0, "y": 1.1, "yanchor": "bottom"},
        margin={"t": 44, "b": 50},
    )
    if counts.is_empty():
        _empty_annotation(figure, "No months match these filters.")
    return figure


def _month_figure(trips: pl.DataFrame, calendar: pl.DataFrame) -> go.Figure:
    counts = (
        calendar.join(
            trips.group_by("month").agg(pl.col("trip_count").sum()),
            on="month",
            how="left",
        )
        .with_columns(pl.col("trip_count").fill_null(0))
        .with_columns(
            (pl.col("trip_count") / pl.col("days")).alias("trips_per_day"),
            pl.col("season")
            .replace_strict(SEASON_COLORS, return_dtype=pl.String)
            .alias("color"),
        )
        .sort("month")
    )
    bars = go.Bar(
        x=counts["month_label"].to_list(),
        y=counts["trips_per_day"].to_list(),
        customdata=counts.select("trip_count", "days").rows(),
        marker={"color": counts["color"].to_list()},
        hovertemplate=(
            "<b>%{x}</b><br>%{y:,.1f} trips per day<br>"
            "%{customdata[0]:,} trips across %{customdata[1]} days<extra></extra>"
        ),
    )
    figure = _chart(go.Figure(data=[bars]), "Trips/day")
    figure.update_xaxes(type="category", tickangle=-35, automargin=True)
    if counts.is_empty():
        _empty_annotation(figure, "No months match these filters.")
    return figure


def _selection_summary(calendar: pl.DataFrame, days: int) -> str:
    if calendar.is_empty():
        return "No covered months match these filters."
    return f"{days:,} calendar days in the selected months"


def _filtered_scope(
    data: pl.DataFrame,
    calendar: pl.DataFrame,
    months: list[str] | None,
    seasons: list[str] | None,
    hours: Sequence[int],
    endpoint: str,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    selected = _selected_calendar(calendar, months, seasons)
    trips = data.filter(
        pl.col("endpoint") == endpoint,
        pl.col("hour").is_between(hours[0], hours[1], closed="both"),
    ).join(selected.select("month", "season"), on="month", how="inner")
    return trips, selected


def _overview_view(
    trips: pl.DataFrame, selected: pl.DataFrame, hours: Sequence[int]
) -> tuple:
    total, mapped, unmapped = trips.select(
        pl.col("trip_count").sum().alias("total"),
        pl.col("trip_count").filter(coordinate_present()).sum().alias("mapped"),
        pl.col("trip_count").filter(~coordinate_present()).sum().alias("unmapped"),
    ).row(0)
    return (
        _hour_figure(trips, selected, hours),
        _month_figure(trips, selected),
        f"{total:,}",
        f"{mapped:,}",
        f"{unmapped:,}",
        _selection_summary(selected, selected["days"].sum()),
    )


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


def _filters(calendar: pl.DataFrame) -> html.Section:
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
            _dropdown(
                "Seasons",
                "season-filter",
                [
                    {"label": label, "value": name}
                    for name, label in SEASON_LABELS.items()
                ],
                "All seasons",
            ),
            html.Div(
                [
                    html.Label(
                        "Local start hour",
                        htmlFor="hour-filter",
                        className="control-label",
                    ),
                    dcc.RangeSlider(
                        id="hour-filter",
                        min=0,
                        max=23,
                        step=1,
                        marks={
                            0: "00:00",
                            6: "06:00",
                            12: "12:00",
                            18: "18:00",
                            23: "23:00",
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


def _map_toggle(
    label: str, element_id: str, options: dict[str, str], selected: str
) -> html.Fieldset:
    return html.Fieldset(
        [
            html.Legend(label, className="control-label"),
            dcc.RadioItems(
                id=element_id,
                options=[
                    {"label": label, "value": key} for key, label in options.items()
                ],
                value=selected,
                inline=True,
                className="map-toggle",
            ),
        ],
        className="map-choice",
    )


def _map_panel(figure: go.Figure, heading: str, description: str) -> html.Section:
    return html.Section(
        [
            html.Div(
                [
                    html.H2(heading, id="map-heading"),
                    html.Div(
                        [
                            _map_toggle(
                                "Endpoint",
                                "endpoint-filter",
                                {"start": "Starts", "end": "Ends"},
                                "start",
                            ),
                            _map_toggle(
                                "View",
                                "map-layer",
                                {"grid": "Grid", "heatmap": "Heatmap"},
                                DEFAULT_LAYER,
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
                        ],
                        className="map-controls",
                    ),
                    html.P(description, id="map-description"),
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
    hourly, monthly, total, mapped, unmapped, summary = initial_overview
    return html.Main(
        [
            html.Header(
                [
                    html.Div(
                        [
                            html.H1("Citi Bike trip explorer"),
                            html.P("New York City · Trip starts in local time"),
                        ],
                        className="page-width",
                    ),
                ],
                className="page-header",
            ),
            html.Div(
                [
                    _filters(calendar),
                    html.Div(
                        [
                            html.Dl(
                                [
                                    _metric("Total trips", "total-trips", total),
                                    _metric("Mapped trips", "mapped-trips", mapped),
                                    _metric(
                                        "Unmapped trips", "unmapped-trips", unmapped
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
                                        "Hourly profile by season",
                                        "Average per day in the selected months.",
                                        "hour-profile",
                                        hourly,
                                    ),
                                    _chart_panel(
                                        "Average trips by month",
                                        "Trips in the selected hours per calendar day.",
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
    trips, selected = _filtered_scope(data, calendar, [], [], ALL_HOURS, "start")
    app = Dash(
        __name__,
        title="Citi Bike trip explorer",
        assets_folder=str(Path(__file__).with_name("assets")),
        update_title=None,
    )
    app.layout = _layout(
        calendar,
        map_view(
            trips,
            selected["days"].sum(),
            limits,
            "start",
            DEFAULT_METRIC,
            DEFAULT_LAYER,
        ),
        _overview_view(trips, selected, ALL_HOURS),
    )

    @app.callback(*OVERVIEW_OUTPUTS, *FILTER_INPUTS, prevent_initial_call=True)
    def redraw_overview(
        months: list[str] | None,
        seasons: list[str] | None,
        hours: Sequence[int],
        endpoint: str,
    ) -> tuple:
        trips, selected = _filtered_scope(
            data, calendar, months, seasons, hours, endpoint
        )
        return _overview_view(trips, selected, hours)

    @app.callback(
        *MAP_OUTPUTS,
        *FILTER_INPUTS,
        Input("map-metric", "value"),
        Input("map-layer", "value"),
        prevent_initial_call=True,
    )
    def redraw_map(
        months: list[str] | None,
        seasons: list[str] | None,
        hours: Sequence[int],
        endpoint: str,
        metric: str,
        layer: str,
    ) -> tuple:
        trips, selected = _filtered_scope(
            data, calendar, months, seasons, hours, endpoint
        )
        return map_view(trips, selected["days"].sum(), limits, endpoint, metric, layer)

    return app
