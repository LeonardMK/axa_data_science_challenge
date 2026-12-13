from pathlib import Path

import polars as pl

from ..operating_reports import REPORT_SCHEMA
from ..periods import months_ending
from .crash_overlay import CELL_KEYS

CATEGORIES = (
    "No recorded casualties",
    "One injured",
    "Multiple injured",
    "Fatal collision",
)
CITY = "NYC overall"
LOCAL = "Trip-start cells"
Z95 = 1.959963984540054


def load_reports(path: Path, months: list[str]) -> pl.DataFrame:
    reports = pl.read_parquet(
        path, glob=False, hive_partitioning=False, use_pyarrow=False
    )
    if reports.schema != REPORT_SCHEMA or any(reports.null_count().row(0)):
        raise ValueError("Invalid operating report schema or missing values.")
    reports = reports.sort("report_month")
    if reports["report_month"].to_list() != months or tuple(months) != months_ending(
        months[-1]
    ):
        raise ValueError(
            "Operating reports must match all twelve dashboard months exactly."
        )
    invalid = reports.filter(
        (pl.col("reported_trips") <= 0)
        | (pl.col("reported_annual_memberships") <= 0)
        | (pl.col("reported_crashes") < 0)
        | (pl.col("annual_member_trips") < 0)
        | (pl.col("annual_member_trips") > pl.col("reported_trips"))
    )
    if invalid.height:
        raise ValueError("Invalid operating report counts or denominators.")
    return reports.with_columns(
        (pl.col("reported_crashes") / pl.col("reported_trips") * 1e6).alias("rate")
    )


def portfolio(reports: pl.DataFrame) -> pl.DataFrame:
    return reports.select(
        trips=pl.col("reported_trips").sum(),
        reports=pl.col("reported_crashes").sum(),
        member_trips=pl.col("annual_member_trips").sum(),
        members=pl.col("reported_annual_memberships").mean(),
    ).with_columns(
        frequency=pl.col("reports") / pl.col("trips"),
        rate=pl.col("reports") / pl.col("trips") * 1e6,
        usage=pl.col("member_trips") / pl.col("members"),
    )


def classify(crashes: pl.DataFrame) -> pl.DataFrame:
    return crashes.with_columns(
        pl.when(pl.col("fatalities") > 0)
        .then(3)
        .when(pl.col("injuries") > 1)
        .then(2)
        .when(pl.col("injuries") == 1)
        .then(1)
        .otherwise(0)
        .alias("category")
    )


def populations(data: pl.DataFrame, crashes: pl.DataFrame) -> dict[str, pl.DataFrame]:
    cells = (
        data.filter(
            (pl.col("coordinate_status") == "mapped") & (pl.col("trip_count") > 0)
        )
        .select(*CELL_KEYS)
        .unique()
    )
    classified = classify(crashes)
    local = classified.filter(pl.col("coordinate_status") == "mapped").join(
        cells, on=CELL_KEYS, how="semi"
    )
    return {CITY: classified, LOCAL: local}


def outcomes(events: pl.DataFrame, reports: int) -> pl.DataFrame:
    counts = [pl.col("category") == index for index in range(len(CATEGORIES))]
    counts.extend([pl.col("cyclists_injured") > 0, pl.col("vehicles") >= 3])
    labels = [*CATEGORIES, "Any cyclist injured", "3+ vehicle fields"]
    totals = events.select(
        [expr.sum().alias(name) for name, expr in zip(labels, counts, strict=True)]
    )
    sample = (
        pl.DataFrame({"label": labels, "cases": totals.row(0)})
        .with_columns(n=pl.lit(events.height or None, dtype=pl.Float64))
        .with_columns(share=pl.col("cases") / pl.col("n"))
    )
    p, n = pl.col("share"), pl.col("n")
    center = p + Z95**2 / (2 * n)
    radius = Z95 * ((p * (1 - p) + Z95**2 / (4 * n)) / n).sqrt()
    scale = reports / (1 + Z95**2 / n)
    return sample.with_columns(
        estimate=p * reports,
        lower=((center - radius) * scale).clip(0, reports),
        upper=((center + radius) * scale).clip(0, reports),
    )


def poisson_rate_interval(base: pl.DataFrame) -> tuple[float, float]:
    count = pl.col("reports")
    center = count + Z95**2 / 2
    radius = Z95 * (count + Z95**2 / 4).sqrt()
    scale = 1e6 / pl.col("trips")
    return base.select(
        low=(center - radius).clip(lower_bound=0) * scale,
        high=(center + radius) * scale,
    ).row(0)
