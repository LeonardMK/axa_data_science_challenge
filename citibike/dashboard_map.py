"""Render exact trip cells and weighted trip density on the NYC map."""

import plotly.graph_objects as go
import polars as pl

from .dashboard_data import GRID_DEGREES

METRIC_LABELS = {
    "trip_count": "Trips",
    "trips_per_day": "Trips per day",
    "trip_share": "Share of selected trips",
}
DEFAULT_METRIC = "trips_per_day"
SHARE_CAP_QUANTILE = 0.9
MINIMUM_SHARE_CAP = 0.005
NYC_CENTER = {"lat": 40.733, "lon": -73.965}
RAMP = ["#effaf2", "#a9dfca", "#60b9a4", "#237f81", "#123856"]
DENSITY_RAMP = [
    [0, "rgba(231,248,238,0)"],
    [0.002, "rgba(170,224,205,0.28)"],
    [0.015, "rgba(96,185,164,0.68)"],
    [0.07, "#409f96"],
    [0.3, "#237480"],
    [1, "#123856"],
]


def coordinate_present() -> pl.Expr:
    return pl.col("lat").is_not_null() & pl.col("lon").is_not_null()


def _share_cap(data: pl.DataFrame) -> float:
    hourly_peaks = data.group_by("month", "hour", "endpoint").agg(
        pl.col("trip_count").sum().alias("total"),
        pl.col("trip_count").filter(coordinate_present()).max().alias("peak"),
    )
    cap = hourly_peaks.select(
        (pl.col("peak") / pl.col("total")).quantile(
            SHARE_CAP_QUANTILE, interpolation="higher"
        )
    ).item()
    return max(cap or 0, MINIMUM_SHARE_CAP)


def color_limits(data: pl.DataFrame, calendar: pl.DataFrame) -> dict[str, float]:
    monthly = (
        data.filter(coordinate_present())
        .group_by("month", "endpoint", "lat", "lon")
        .agg(pl.col("trip_count").sum())
        .join(calendar.select("month", "days"), on="month", how="inner")
    )
    count = (
        monthly.group_by("endpoint", "lat", "lon")
        .agg(pl.col("trip_count").sum())
        .select(pl.col("trip_count").max())
        .item()
    )
    daily_rate = monthly.select((pl.col("trip_count") / pl.col("days")).max()).item()
    return {
        "trip_count": max(count or 0, 1),
        "trips_per_day": max(daily_rate or 0, 1),
        "trip_share": _share_cap(data),
    }


def _map_cells(trips: pl.DataFrame, days: int) -> pl.DataFrame:
    selected_trips = trips["trip_count"].sum()
    return (
        trips.filter(coordinate_present())
        .group_by("lat", "lon")
        .agg(pl.col("trip_count").sum())
        .with_columns(
            (pl.col("trip_count") / max(days, 1)).alias("trips_per_day"),
            (pl.col("trip_count") / max(selected_trips, 1)).alias("trip_share"),
        )
        .sort("lat", "lon")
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
        "Trip share", [fraction**exponent for fraction in fractions], labels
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


def _grid(
    cells: pl.DataFrame, metric: str, maximum: float, endpoint: str
) -> go.Choroplethmap:
    exponent = 0.4
    features = [
        _cell_feature(lat, lon) for lat, lon in cells.select("lat", "lon").iter_rows()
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
        customdata=cells.select(*METRIC_LABELS).rows(),
        hovertemplate=(
            f"<b>Trip {endpoint}s in this cell</b><br>"
            "%{customdata[0]:,} trips<br>"
            "%{customdata[1]:,.2f} trips per day<br>"
            "%{customdata[2]:.2%} of selected trips<extra></extra>"
        ),
    )


def _heatmap(cells: pl.DataFrame, metric: str, maximum: float) -> go.Densitymap:
    return go.Densitymap(
        lat=cells["lat"].to_list(),
        lon=cells["lon"].to_list(),
        z=cells[metric].to_list(),
        zauto=False,
        zmin=0,
        zmax=maximum,
        colorscale=DENSITY_RAMP,
        colorbar=_colorbar("Intensity", [0, maximum], ["Lower", "Higher"]),
        showscale=not cells.is_empty(),
        radius=38,
        opacity=0.88,
        hoverinfo="skip",
    )


def _map_description(layer: str, metric: str, total: int, maximum: float) -> str:
    if layer == "heatmap":
        detail = "Smoothed intensity varies with zoom. Use Grid for exact cell values."
    else:
        detail = f"Hover for values in each {GRID_DEGREES}° cell."
    if metric == "trip_share":
        detail += f" Share uses all {total:,} selected trips, including unmapped trips."
        if layer == "grid":
            detail += f" The darkest color starts at {_percent(maximum)}."
    return detail


def map_view(
    trips: pl.DataFrame,
    days: int,
    limits: dict[str, float],
    endpoint: str,
    metric: str,
    layer: str,
) -> tuple[go.Figure, str, str]:
    cells = _map_cells(trips, days)
    maximum = limits[metric]
    trace = (
        _heatmap(cells, metric, maximum)
        if layer == "heatmap"
        else _grid(cells, metric, maximum, endpoint)
    )
    figure = go.Figure(data=[trace])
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
    )
    if cells.is_empty():
        figure.add_annotation(
            text="No mappable trips for this selection.",
            x=0.5,
            y=0.5,
            xref="paper",
            yref="paper",
            showarrow=False,
            bgcolor="#FFFFFF",
            borderpad=10,
        )
    return (
        figure,
        f"Trip {endpoint}s by location",
        _map_description(layer, metric, trips["trip_count"].sum(), maximum),
    )
