from math import inf, isfinite
from sys import float_info

import polars as pl

from .evidence import CATEGORIES, Z95

BASIC = {
    "admin": ("Administration (USD per policy)", 2, None),
    "loading": ("Risk loading (% of losses)", 20, None),
    "commission": ("Commission (% of premium)", 10, 100),
    "margin": ("Target margin (% of premium)", 10, 100),
}
ADVANCED = {
    "usage_factor": ("Relative annual usage (%)", 100, None),
    "risk": ("Relative risk per trip (%)", 100, None),
    "uplift": ("Reporting uplift (%)", 0, None),
}
ALLOCATION = {
    "fixed": ("Annual fixed costs (USD)", 0, None),
    "adoption": ("Adoption (%)", 10, 100),
}
RETAIL = {"price": ("Retail price (USD/year)", 9.99, None)}
COVER = {
    f"{key}{index}": (f"{category} · {title}", value, limit)
    for index, (category, amount) in enumerate(
        zip(CATEGORIES, (200, 1000, 5000, 25000), strict=True)
    )
    for key, title, value, limit in (
        ("pay", "paid (%)", 50, 100),
        ("cost", "mean payout (USD)", amount, None),
    )
}
FIELDS = {**ALLOCATION, **BASIC, **ADVANCED, **COVER, **RETAIL}
DEFAULTS = {key: spec[1] for key, spec in FIELDS.items()}


def field_errors(values):
    errors = {
        key: input_error(values[key], limit) for key, (_, _, limit) in FIELDS.items()
    }
    if not (errors["commission"] or errors["margin"]):
        if values["commission"] + values["margin"] >= 100:
            errors["margin"] = "Commission and margin must total less than 100%."
    return errors


def input_error(value, limit):
    maximum = inf if limit is None else limit
    if value is not None and isfinite(value) and 0 <= value <= maximum:
        return ""
    return (
        "Enter a non-negative number."
        if limit is None
        else f"Enter a value between 0 and {limit}%."
    )


def validate(values):
    for key, error in field_errors(values).items():
        if error:
            raise ValueError(f"{FIELDS[key][0]}: {error}")


DRIVERS = {
    "admin": "Administration",
    "severity": "Payout size",
    "usage_factor": "Usage",
    "risk": "Risk per trip",
    "commission": "Commission",
    "margin": "Target margin",
    "loading": "Risk loading",
    "fixed": "Fixed costs",
    "adoption": "Adoption",
    "uplift": "Reporting uplift",
    **{f"pay{i}": f"Paid share · {category}" for i, category in enumerate(CATEGORIES)},
}


def assumptions(values):
    validate(values)
    baseline = pl.DataFrame(
        [values], schema={key: pl.Float64 for key in FIELDS}
    ).with_columns(
        scenario=pl.lit("Current"), driver=pl.lit("Current"), severity=pl.lit(1.0)
    )
    variants = [baseline]
    for key, label in DRIVERS.items():
        for factor, direction in ((0.8, "−20%"), (1.2, "+20%")):
            change = pl.col(key) * factor
            if key == "adoption" or key.startswith("pay"):
                change = change.clip(0, 100)
            variants.append(
                baseline.with_columns(
                    change.alias(key),
                    driver=pl.lit(label),
                    scenario=pl.lit(f"{label} {direction}"),
                )
            )
    return pl.concat(variants, how="vertical").filter(
        pl.col("commission") + pl.col("margin") < 100
    )


def payment_moments(payments, shares):
    mean = pl.sum_horizontal(
        [cost * share for cost, share in zip(payments, shares, strict=True)]
    )
    variance = pl.sum_horizontal(
        [
            (cost - mean) ** 2 * share
            for cost, share in zip(payments, shares, strict=True)
        ]
    )
    return mean, variance


def model(base, distribution, values):
    shares = distribution.head(len(CATEGORIES))["share"]
    if shares.null_count():
        raise ValueError("No matching NYPD collisions. Choose a populated geography.")
    payment_rates = [pl.col(f"pay{i}") / 100 for i in range(len(shares))]
    rates = [rate * share for rate, share in zip(payment_rates, shares, strict=True)]
    payments = [rate * pl.col(f"cost{i}") for i, rate in enumerate(payment_rates)]
    mean, variance = payment_moments(payments, shares)
    mix_variance = variance / distribution.item(0, "n")
    return (
        assumptions(values)
        .join(base, how="cross")
        .with_columns(
            policies=pl.col("members") * pl.col("adoption") / 100,
            events=pl.col("usage")
            * pl.col("frequency")
            * pl.col("usage_factor")
            / 100
            * pl.col("risk")
            / 100
            * (1 + pl.col("uplift") / 100),
            paid_share=pl.sum_horizontal(rates),
            per_event=mean * pl.col("severity"),
            log_variance=pl.when((pl.col("reports") > 0) & (mean > 0)).then(
                1 / pl.col("reports") + mix_variance / mean**2
            ),
        )
        .with_columns(
            claims=pl.col("policies") * pl.col("events") * pl.col("paid_share"),
            pure=pl.col("events") * pl.col("per_event"),
            revenue=pl.col("policies") * pl.col("price"),
        )
    )


def minimum_policies(fixed: pl.Expr, contribution: pl.Expr) -> pl.Expr:
    rounded_up = (fixed / contribution).ceil().clip(lower_bound=1)
    previous = (rounded_up - 1).clip(lower_bound=1)
    shortfall = fixed - previous * contribution
    rounding_tolerance = 4 * float_info.epsilon * previous * pl.col("price")
    return pl.when(contribution > 0).then(
        pl.when(shortfall <= rounding_tolerance).then(previous).otherwise(rounded_up)
    )


def economics(base, distribution, values):
    volume, pure, fixed = pl.col("policies"), pl.col("pure"), pl.col("fixed")
    net = 1 - pl.col("commission") / 100
    target = (100 - pl.col("commission") - pl.col("margin")) / 100
    contribution = pl.col("price") * net - pure - pl.col("admin")
    expense = pl.col("admin") + pl.col("overhead")
    loaded = pure + pl.col("loading_cost")
    factor = (Z95 * pl.col("log_variance").sqrt()).exp()
    result = (
        model(base, distribution, values)
        .with_columns(
            losses=pure * volume,
            loading_cost=pure * pl.col("loading") / 100,
            overhead=pl.when(fixed == 0)
            .then(0.0)
            .when(volume > 0)
            .then(fixed / volume),
            result=contribution * volume - fixed,
            minimum=minimum_policies(fixed, contribution),
            loss_ratio=pl.when(pl.col("revenue") > 0).then(
                pure / pl.col("price") * 100
            ),
        )
        .with_columns(
            required=(loaded + expense) / target,
            price_low=(loaded / factor + expense) / target,
            price_high=(loaded * factor + expense) / target,
            threshold=pl.col("minimum") / pl.col("members") * 100,
            delta=pl.col("result") - pl.col("result").first(),
        )
    )
    result = result.with_columns(
        distribution_cost=pl.col("required")
        * ((pl.col("commission") + pl.col("margin")) / 100)
    )
    if result.select(
        pl.any_horizontal(
            pl.selectors.float().is_infinite() | pl.selectors.float().is_nan()
        ).any()
    ).item():
        raise ValueError("Inputs exceed the supported numerical range.")
    return result


def price_impacts(scenarios):
    change = pl.col("required") - pl.col("required").first()
    effects = (
        scenarios.with_columns(change=change)
        .slice(1)
        .group_by("driver", maintain_order=True)
        .agg(low=pl.col("change").min(), high=pl.col("change").max(), samples=pl.len())
        .filter(pl.col("samples") == 2)
        .with_columns(span=pl.col("high") - pl.col("low"))
        .filter(pl.col("span") > 0)
        .sort("span", descending=True, maintain_order=True)
    )
    extent = pl.max_horizontal(pl.col("low").abs(), pl.col("high").abs()).max()
    return effects.with_columns(
        left_width=-50 * pl.col("low") / extent,
        right_width=50 * pl.col("high") / extent,
    )
