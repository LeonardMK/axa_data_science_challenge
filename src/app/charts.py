"""Build the hourly and monthly dashboard charts."""

from collections.abc import Sequence

import plotly.graph_objects as go
import polars as pl

from .brand import COLORS
from .crash_overlay import CRASH_LABELS

FONT = "Source Sans 3, Segoe UI, system-ui, sans-serif"


def _empty_annotation(figure: go.Figure, label: str) -> None:
    figure.add_annotation(
        text=label,
        x=0.5,
        y=0.5,
        xref="paper",
        yref="paper",
        showarrow=False,
        bgcolor=COLORS["surface"],
        borderpad=10,
        font={"color": COLORS["ink"], "family": FONT, "size": 13},
    )


def _chart(figure: go.Figure) -> go.Figure:
    figure.update_layout(
        font={"family": FONT, "size": 11, "color": COLORS["ink"]},
        template="none",
        margin={"l": 54, "r": 14, "t": 20, "b": 38},
        showlegend=False,
        paper_bgcolor=COLORS["surface"],
        plot_bgcolor=COLORS["surface"],
        yaxis={
            "title": "Trips",
            "gridcolor": COLORS["border"],
            "rangemode": "tozero",
            "tickformat": ",~s",
            "fixedrange": True,
        },
        xaxis={"showgrid": False, "fixedrange": True},
    )
    return figure


def _time_counts(
    data: pl.DataFrame, periods: pl.DataFrame, period: str, measure: str
) -> pl.DataFrame:
    counts = data.group_by(period).agg(pl.col(measure).sum())
    return (
        periods.join(counts, on=period, how="left")
        .with_columns(pl.col(measure).fill_null(0))
        .sort(period)
    )


def _add_crash_profile(
    figure: go.Figure, crashes: pl.DataFrame, periods: pl.DataFrame, period: str
) -> None:
    counts = _time_counts(crashes, periods, period, "crash_count")
    x_column = "month_label" if period == "month" else "hour"
    hover_period = "%{x}" if period == "month" else "%{x:02d}:00"
    figure.add_trace(
        go.Scatter(
            name=CRASH_LABELS[0],
            x=counts[x_column].to_list(),
            y=counts["crash_count"].to_list(),
            yaxis="y2",
            mode="lines+markers",
            line={"color": COLORS["crash-series"], "width": 2.5, "dash": "dash"},
            marker={"symbol": "diamond", "size": 6},
            hovertemplate=f"<b>{hover_period}</b><br>%{{y:,}} cyclist-involved crashes<extra></extra>",
        )
    )


def _crash_axis(figure: go.Figure) -> None:
    figure.update_layout(
        yaxis2={
            "title": {"text": "Crashes", "font": {"color": COLORS["crash-series"]}},
            "overlaying": "y",
            "side": "right",
            "rangemode": "tozero",
            "showgrid": False,
            "fixedrange": True,
            "tickformat": ",d",
            "dtick": 1 if max(figure.data[-1].y, default=0) < 5 else None,
        },
        showlegend=True,
        legend={"orientation": "h", "x": 0, "y": 1.03, "yanchor": "bottom"},
        margin={"r": 54, "t": 48},
    )


def hour_figure(
    trips: pl.DataFrame, days: int, hours: Sequence[int], crashes: pl.DataFrame | None
) -> go.Figure:
    figure = _chart(go.Figure())
    if days and hours[0] < hours[1]:
        hour_range = pl.DataFrame(
            {"hour": pl.int_range(*hours, dtype=trips.schema["hour"], eager=True)}
        )
        counts = _time_counts(trips, hour_range, "hour", "trip_count")
        figure.add_trace(
            go.Scatter(
                name="Trips",
                x=counts["hour"].to_list(),
                y=counts["trip_count"].to_list(),
                mode="lines+markers",
                line={"color": COLORS["accent"], "width": 2.5},
                marker={"color": COLORS["accent"], "size": 5},
                hovertemplate="<b>%{x:02d}:00</b><br>%{y:,} trips<extra></extra>",
            )
        )
        if crashes is not None:
            _add_crash_profile(figure, crashes, hour_range, "hour")
            _crash_axis(figure)
    figure.update_xaxes(
        range=[hours[0] - 0.5, max(hours[0], hours[1] - 1) + 0.5],
        tick0=hours[0],
        dtick=1 if hours[1] - hours[0] <= 6 else 3,
        tickformat="02d",
        title="Local hour" if crashes is not None else "Local start hour",
    )
    figure.update_layout(margin={"b": 50})
    _time_annotation(figure, days, hours)
    return figure


def month_figure(
    trips: pl.DataFrame,
    calendar: pl.DataFrame,
    days: int,
    hours: Sequence[int],
    crashes: pl.DataFrame | None,
) -> go.Figure:
    counts = _time_counts(trips, calendar, "month", "trip_count")
    figure = _chart(
        go.Figure(
            data=[
                go.Bar(
                    name="Trips",
                    x=counts["month_label"].to_list(),
                    y=counts["trip_count"].to_list(),
                    marker={"color": COLORS["accent"]},
                    hovertemplate="<b>%{x}</b><br>%{y:,} trips<extra></extra>",
                )
            ]
        )
    )
    if crashes is not None and days and hours[0] < hours[1]:
        _add_crash_profile(figure, crashes, calendar, "month")
        _crash_axis(figure)
    figure.update_xaxes(type="category", tickangle=-35, automargin=True)
    _time_annotation(figure, days, hours)
    return figure


def _time_annotation(figure: go.Figure, days: int, hours: Sequence[int]) -> None:
    if not days:
        _empty_annotation(figure, "No months match these filters.")
    elif hours[0] == hours[1]:
        _empty_annotation(figure, "The selected time range is empty.")
