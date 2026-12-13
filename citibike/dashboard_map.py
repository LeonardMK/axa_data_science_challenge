"""Render ride activity in a fixed geographic grid."""

import plotly.graph_objects as go
import polars as pl

from .dashboard_crashes import CELL_KEYS, CRASH_COLOR, CRASH_MEASURES
from .dashboard_data import GRID_DEGREES

METRIC_LABELS = {
    "trip_count": "Trips",
    "trips_per_day": "Trips per selected calendar day",
    "trip_share": "Share of mapped trips",
}
DEFAULT_METRIC = "trips_per_day"
SHARE_CAP_QUANTILE = 0.9
MINIMUM_SHARE_CAP = 0.005
NYC_CENTER = {"lat": 40.733, "lon": -73.965}
MAX_CRASH_MARKER_SIZE = 14
RAMP = ["#edf0ff", "#c2caff", "#8593ed", "#4a52c9", "#00008f"]


def _mapped(data: pl.DataFrame) -> pl.DataFrame:
    return data.filter(pl.col("coordinate_status") == "mapped")


def _share_cap(mapped: pl.DataFrame) -> float:
    hourly_peaks = (
        mapped.group_by("month", "hour", *CELL_KEYS)
        .agg(pl.col("trip_count").sum())
        .group_by("month", "hour")
        .agg(
            pl.col("trip_count").sum().alias("total"),
            pl.col("trip_count").max().alias("peak"),
        )
    )
    cap = hourly_peaks.select(
        (pl.col("peak") / pl.col("total")).quantile(
            SHARE_CAP_QUANTILE, interpolation="higher"
        )
    ).item()
    return max(cap or 0, MINIMUM_SHARE_CAP)


def color_limits(trips: pl.DataFrame, calendar: pl.DataFrame) -> dict[str, float]:
    mapped = _mapped(trips)
    monthly = (
        mapped.group_by("month", *CELL_KEYS)
        .agg(pl.col("trip_count").sum())
        .join(calendar.select("month", "days"), on="month", how="inner")
    )
    count = (
        monthly.group_by(*CELL_KEYS)
        .agg(pl.col("trip_count").sum())
        .select(pl.col("trip_count").max())
        .item()
    )
    daily_rate = monthly.select((pl.col("trip_count") / pl.col("days")).max()).item()
    return {
        "trip_count": float(max(count or 0, 1)),
        "trips_per_day": float(max(daily_rate or 0, 1)),
        "trip_share": _share_cap(mapped),
    }


def _map_cells(trips: pl.DataFrame, days: int) -> pl.DataFrame:
    return (
        _mapped(trips)
        .group_by(*CELL_KEYS)
        .agg(pl.col("trip_count").sum())
        .with_columns(
            (pl.col("trip_count") / max(days, 1)).alias("trips_per_day"),
            (
                pl.col("trip_count") / pl.col("trip_count").sum().clip(lower_bound=1)
            ).alias("trip_share"),
        )
        .sort(*CELL_KEYS)
    )


def _cell_feature(lat: float, lon: float) -> dict:
    half_width = GRID_DEGREES / 2
    west, east = [round(lon + offset, 6) for offset in (-half_width, half_width)]
    south, north = [round(lat + offset, 6) for offset in (-half_width, half_width)]
    return {
        "type": "Feature",
        "id": f"{lat:.4f},{lon:.4f}",
        "properties": {},
        "geometry": {
            "type": "Polygon",
            "coordinates": [
                [
                    [west, south],
                    [east, south],
                    [east, north],
                    [west, north],
                    [west, south],
                ]
            ],
        },
    }


def _colorbar(title: str, tickvals: list[float], ticktext: list[str]) -> dict:
    return {
        "title": {"text": title, "font": {"size": 11}},
        "tickmode": "array",
        "tickvals": tickvals,
        "ticktext": ticktext,
        "tickfont": {"size": 10},
        "thickness": 11,
        "len": 0.53,
        "x": 0.98,
        "xanchor": "right",
        "y": 0.48,
        "bgcolor": "rgba(255,255,255,0.92)",
        "outlinewidth": 0,
    }


def _percent(value: float) -> str:
    return f"{value * 100:.2f}".rstrip("0").rstrip(".") + "%"


def _share_colorbar(maximum: float, exponent: float) -> dict:
    fractions = [0, 0.10, 0.25, 0.50, 1]
    labels = [_percent(maximum * fraction) for fraction in fractions]
    labels[-1] = f"≥ {labels[-1]}"
    return _colorbar(
        "Share of mapped trips",
        [fraction**exponent for fraction in fractions],
        labels,
    )


def _volume_colorbar(metric: str, maximum: float, exponent: float) -> dict:
    precision = 0 if metric == "trip_count" else 1
    values = sorted(
        {
            min(round(maximum * fraction ** (1 / exponent), precision), maximum)
            for fraction in (0, 0.25, 0.5, 0.75, 1)
        }
    )
    return _colorbar(
        METRIC_LABELS[metric],
        [(value / maximum) ** exponent for value in values],
        [f"{value:,.{precision}f}" for value in values],
    )


def _grid(cells: pl.DataFrame, metric: str, maximum: float) -> go.Choroplethmap:
    exponent = 0.4
    features = [
        _cell_feature(lat, lon) for lat, lon in cells.select(*CELL_KEYS).iter_rows()
    ]
    values = cells.select(
        (pl.col(metric) / maximum).clip(0, 1).pow(exponent)
    ).to_series()
    colorbar = (
        _share_colorbar(maximum, exponent)
        if metric == "trip_share"
        else _volume_colorbar(metric, maximum, exponent)
    )
    return go.Choroplethmap(
        geojson={"type": "FeatureCollection", "features": features},
        featureidkey="id",
        locations=[feature["id"] for feature in features],
        z=values.to_list(),
        zauto=False,
        zmin=0,
        zmax=1,
        colorscale=RAMP,
        colorbar=colorbar,
        showscale=not cells.is_empty(),
        marker={"opacity": 0.83, "line": {"width": 0}},
        customdata=cells.select("trip_count", "trips_per_day", "trip_share").rows(),
        hovertemplate=(
            "<b>Trips from this cell</b><br>"
            "%{customdata[0]:,} trips<br>"
            "%{customdata[1]:,.2f} trips per selected calendar day<br>"
            "%{customdata[2]:.2%} of mapped trips<extra></extra>"
        ),
    )


def _crash_markers(cells: pl.DataFrame) -> go.Scattermap:
    counts = cells["crash_count"]
    return go.Scattermap(
        name="Cyclist-involved crashes",
        mode="markers",
        lat=cells["lat"].to_list(),
        lon=cells["lon"].to_list(),
        customdata=cells.select(*CRASH_MEASURES).rows(),
        marker={
            "size": counts.to_list(),
            "sizemode": "area",
            "sizeref": 2 * max(counts.max() or 0, 1) / MAX_CRASH_MARKER_SIZE**2,
            "sizemin": 3,
            "opacity": 0.85,
            "color": CRASH_COLOR,
        },
        hovertemplate=(
            "<b>Crashes in this cell</b><br>"
            "%{customdata[0]:,} crashes<br>"
            "%{customdata[1]:,} cyclists injured<br>"
            "%{customdata[2]:,} cyclists killed<extra></extra>"
        ),
    )


def _selected_outline(center: list[float]) -> go.Scattermap:
    points = _cell_feature(*center)["geometry"]["coordinates"][0]
    return go.Scattermap(
        mode="lines",
        lon=[lon for lon, _ in points],
        lat=[lat for _, lat in points],
        line={"color": "#203738", "width": 3},
        hoverinfo="skip",
    )


def _has_crash_markers(crashes: pl.DataFrame | None) -> bool:
    return crashes is not None and not crashes.is_empty()


def map_figure(
    trips: pl.DataFrame,
    days: int,
    limits: dict[str, float],
    metric: str,
    *,
    crashes: pl.DataFrame | None = None,
    selected_cell: list[float] | None = None,
) -> go.Figure:
    cells = _map_cells(trips, days)
    trace = _grid(cells, metric, limits[metric])
    figure = go.Figure(data=[trace])
    if _has_crash_markers(crashes):
        figure.add_trace(_crash_markers(crashes))
    if selected_cell is not None:
        figure.add_trace(_selected_outline(selected_cell))
    figure.update_layout(
        map={
            "style": "carto-positron",
            "center": NYC_CENTER,
            "zoom": 10.1,
            "uirevision": "nyc-map",
        },
        margin={"l": 0, "r": 0, "t": 0, "b": 0},
        hoverlabel={"bgcolor": "#FFFFFF"},
        uirevision="nyc-map",
        showlegend=False,
    )
    if cells.is_empty() and not _has_crash_markers(crashes):
        figure.add_annotation(
            text="No mapped trips match this selection.",
            x=0.5,
            y=0.5,
            xref="paper",
            yref="paper",
            showarrow=False,
            bgcolor="#FFFFFF",
            borderpad=10,
        )
    return figure
