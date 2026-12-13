from datetime import date

import polars as pl
import pytest
from dash import no_update

from src.app.crash_overlay import CRASH_FIELDS, OUTCOME_FIELDS, load_insurance_crashes
from src.app.dashboard import create_app
from src.app.data import DASHBOARD_SCHEMA
from src.app.evidence import CITY, LOCAL, load_reports, outcomes, populations, portfolio
from src.app.insurance import break_even, comparison, results
from src.app.pricing import DEFAULTS, economics
from src.crashes.schema import CRASH_SCHEMA
from src.operating_reports import REPORT_SCHEMA
from src.periods import months_ending

MONTHS = list(months_ending("2026-04"))


@pytest.fixture
def reports(tmp_path):
    path = tmp_path / "metrics.parquet"
    rows = [
        (
            month,
            int(i == 0),
            1000 if i == 0 else 9000,
            500,
            500 if i == 0 else 8500,
            90 if i % 2 else 110,
            1,
            "report.pdf",
            3,
            4,
        )
        for i, month in enumerate(MONTHS)
    ]
    pl.DataFrame(rows, schema=REPORT_SCHEMA, orient="row").write_parquet(path)
    return path


def test_reports_use_stock_mean_and_volume_weighted_rate(reports):
    monthly = load_reports(reports, MONTHS)
    assert monthly["rate"].to_list() == [1000] + [0] * 11
    assert portfolio(monthly).row(0, named=True) == pytest.approx(
        dict(
            trips=100000,
            reports=1,
            member_trips=6000,
            members=100,
            frequency=0.00001,
            rate=10,
            usage=60,
        )
    )


@pytest.mark.parametrize(
    "column,value",
    [
        ("report_month", MONTHS[0]),
        ("reported_trips", 0),
        ("reported_crashes", -1),
        ("reported_annual_memberships", 0),
        ("reported_trips", None),
    ],
)
def test_bad_reports(reports, column, value):
    pl.read_parquet(reports).with_columns(
        pl.lit(value, dtype=REPORT_SCHEMA[column]).alias(column)
    ).write_parquet(reports)
    with pytest.raises(ValueError):
        load_reports(reports, MONTHS)


def samples():
    events = pl.DataFrame(
        dict(
            injuries=[0, 1, 2, 1],
            fatalities=[0, 0, 0, 1],
            cyclists_injured=[0, 1, 1, 0],
            vehicles=[1, 3, 2, 2],
            lat=[1, 1, 2, None],
            lon=[1, 1, 2, None],
            coordinate_status=["mapped"] * 3 + ["missing"],
        )
    )
    data = events.head(2).with_columns(trip_count=pl.lit(1))
    return populations(data, events)


def test_categories_and_geography():
    groups = samples()
    assert groups[CITY]["category"].to_list() == [0, 1, 2, 3]
    assert groups[LOCAL].height == 2
    distribution = outcomes(groups[CITY], 100)
    assert distribution["estimate"].to_list() == [25, 25, 25, 25, 50, 25]
    assert distribution.item(4, "lower") == pytest.approx(15.0039, abs=0.001)
    assert distribution.item(4, "upper") == pytest.approx(84.9961, abs=0.001)
    assert outcomes(groups[CITY], 0)["upper"].sum() == 0


def test_empty_sample():
    distribution = outcomes(samples()[LOCAL].clear(), 100)
    assert "No matching" in comparison(LOCAL, distribution).children
    assert results(None, distribution, DEFAULTS).role == "alert"


def simulate(**settings):
    base = pl.DataFrame(
        dict(members=[100], usage=[100], frequency=[0.001], reports=[100])
    )
    distribution = outcomes(samples()[CITY].head(1), 100)
    values = DEFAULTS | dict(fixed=35, price=20) | settings
    return economics(base, distribution, values)


def test_pricing_identity_and_sensitivity():
    variants = simulate()
    row = variants.row(0, named=True)
    assert row["policies"] == 10
    assert row["pure"] == 10
    assert row["claims"] == 0.5
    assert row["loss_ratio"] == 50
    assert row["required"] == pytest.approx((10 + 2 + 2 + 3.5) / 0.8)
    assert row["result"] == 25
    assert row["minimum"] == 6
    assert row["threshold"] == 6
    assert variants.height == 29
    assert variants.filter(pl.col("scenario") == "Payout size +20%").item(
        0, "delta"
    ) == pytest.approx(-20)
    assert simulate(uplift=100).item(0, "pure") == 20
    assert simulate(pay0=0).item(0, "losses") == 0
    assert simulate(adoption=95)["policies"].max() == 100


def test_zero_volume_and_unprofitable():
    row = simulate(adoption=0).row(0, named=True)
    assert row["required"] is None and row["result"] == -35
    row = simulate(price=0).row(0, named=True)
    assert row["loss_ratio"] is None
    assert "No positive" in break_even(row)
    assert "Unreachable" in break_even(simulate(fixed=1000).row(0, named=True))


@pytest.mark.parametrize(
    "settings",
    [
        dict(price=None),
        dict(fixed=-1),
        dict(pay1=101),
        dict(commission=60, margin=40),
        dict(risk=1e300, usage_factor=1e300),
    ],
)
def test_invalid_parameters(settings):
    with pytest.raises(ValueError):
        simulate(**settings)


def test_dashboard_with_reports(tmp_path, reports):
    trips = pl.DataFrame(
        [(m, 1, 40.7025, -73.9925, 3, "mapped") for m in MONTHS],
        schema=DASHBOARD_SCHEMA,
        orient="row",
    )
    schema = {field: CRASH_SCHEMA[field] for field in (*CRASH_FIELDS, *OUTCOME_FIELDS)}
    rows = [
        (
            m,
            date.fromisoformat(m + "-01"),
            "01:00",
            40.702,
            -73.992,
            1,
            0,
            "Bike",
            "Car",
            None,
            None,
            None,
            1,
            0,
        )
        for m in MONTHS
    ]
    path = tmp_path / "crashes.parquet"
    pl.DataFrame(rows, schema=schema, orient="row").write_parquet(path)
    app = create_app(trips, load_insurance_crashes(path), reports)
    response = app.server.test_client().get("/_dash-layout")
    assert response.status_code == 200
    assert b"Insurance Simulator" in response.data
    assert b"Mean membership stock" not in response.data
    assert b"Estimated trips per member-year" in response.data

    def callback(prefix):
        return next(
            v["callback"].__wrapped__
            for k, v in app.callback_map.items()
            if prefix in k
        )

    for changed, selected, fragment, expected in (
        ("view-location.hash", "portfolio", "#pricing", "pricing"),
        ("view-location.hash", "pricing", "#unknown", "portfolio"),
        ("view-location.hash", "pricing", None, "portfolio"),
        ("views.value", "risk", "#pricing", "risk"),
    ):
        navigation = post_navigation(app, changed, selected, fragment)
        assert navigation["views"]["value"] == expected
        if changed == "views.value":
            assert navigation["view-location"]["hash"] == "#risk"

    reset = callback("geography.value")(1)
    assert reset == (CITY, *DEFAULTS.values())
    calculate = callback("scenario-results")
    assert calculate(LOCAL, *reset[1:-1])[0].children

    price_keys = [key for key in DEFAULTS if key != "price"]

    def calculate_changes(**changes):
        settings = DEFAULTS | changes
        return calculate(CITY, *(settings[key] for key in price_keys))

    unavailable = calculate_changes(fixed=100, adoption=0)
    assert unavailable[:2] == (no_update, no_update)
    assert "Enter positive adoption" in unavailable[2]
    assert calculate_changes(fixed=0, adoption=0)[0].children

    for value in (None, 120):
        invalid = calculate_changes(adoption=value)
        assert invalid[:2] == (no_update, no_update)
        assert "Check the highlighted fields" in invalid[2]
        assert (
            invalid[3 + price_keys.index("adoption")]
            == "Enter a value between 0 and 100%."
        )
    invalid = calculate_changes(commission=95)
    assert "Commission and margin" in invalid[3 + price_keys.index("margin")]
    overflow = calculate_changes(cost0=1e300)
    assert overflow[:2] == (no_update, no_update)
    assert "Inputs exceed the supported numerical range." in overflow[2]

    portfolio_callback = callback("portfolio-estimates")
    assert portfolio_callback(*reset)[0][0].children
    assert portfolio_callback(*reset[:-1], None) == (
        no_update,
        "Portfolio estimates have not updated. Check the highlighted fields.",
        "Enter a non-negative number.",
    )
    retail_overflow = portfolio_callback(*reset[:-1], 1e308)
    assert retail_overflow[0] is no_update
    assert "Inputs exceed the supported numerical range." in retail_overflow[1]
    pricing = next(
        item
        for key, item in app.callback_map.items()
        if "scenario-summary.children" in key
    )
    assert "input-price" not in {item["id"] for item in pricing["inputs"]}
    assert b"Estimated annual premium" in response.data
    assert b"Advanced assumptions" in response.data
    assert b"impact-axis" in response.data


def post_navigation(app, changed, selected, fragment):
    output = next(key for key in app.callback_map if "view-location.hash" in key)
    with app.server.test_client() as client:
        response = client.post(
            "/_dash-update-component",
            json={
                "output": output,
                "outputs": [
                    {"id": "views", "property": "value"},
                    {"id": "view-location", "property": "hash"},
                ],
                "inputs": [
                    {"id": "views", "property": "value", "value": selected},
                    {"id": "view-location", "property": "hash", "value": fragment},
                ],
                "state": [],
                "changedPropIds": [changed],
            },
        )
    assert response.status_code == 200
    return response.get_json()["response"]


@pytest.mark.parametrize("explicit", [True, False])
def test_report_discovery(tmp_path, explicit):
    from unittest.mock import patch

    from src.main import main

    path = tmp_path / "operating_reports/monthly_operating_metrics.parquet"
    path.parent.mkdir()
    path.touch()
    args = ["serve", "--data", str(tmp_path / "dashboard.parquet")]
    if explicit:
        args.extend(["--reports", str(path)])
    with (
        patch("src.main.load_dashboard_data") as trips,
        patch("src.app.crash_overlay.load_insurance_crashes") as events,
        patch("src.app.dashboard.create_app") as create,
    ):
        main(args)
    create.assert_called_once_with(trips.return_value, events.return_value, path)


def test_poisson_rate_and_empty_year():
    from src.app.evidence import poisson_rate_interval

    annual = pl.DataFrame({"reports": [377], "trips": [45526969]})
    assert poisson_rate_interval(annual) == pytest.approx((7.486039, 9.159951))
    low, high = poisson_rate_interval(annual.with_columns(reports=pl.lit(0)))
    assert low == 0 and high > 0


def test_price_interval_holds_expenses_fixed():
    row = simulate().row(0, named=True)
    assert row["log_variance"] == pytest.approx(0.01)
    assert row["price_low"] == pytest.approx((12 / 1.2165225 + 5.5) / 0.8, rel=0.00001)
    assert row["price_high"] == pytest.approx((12 * 1.2165225 + 5.5) / 0.8, rel=0.00001)
    assert simulate(adoption=0).item(0, "price_low") is None
    assert simulate(pay0=0).item(0, "price_high") is None


def test_outcome_mix_variance_tracks_weighted_payments():
    base = pl.DataFrame(
        dict(members=[100], usage=[100], frequency=[0.001], reports=[100])
    )
    mix = outcomes(samples()[CITY], 100)
    values = DEFAULTS | dict(cost0=0, cost1=0, cost2=200, cost3=200)
    row = economics(base, mix, values).row(0, named=True)
    assert row["log_variance"] == pytest.approx(0.01 + 0.25)
    assert row["price_low"] < row["required"] < row["price_high"]
    zero = base.with_columns(reports=pl.lit(0), frequency=pl.lit(0.0))
    assert economics(zero, mix, values).item(0, "price_high") is None


def test_retail_and_adoption_only_affect_premium_through_allocation():
    baseline = simulate(fixed=0).row(0, named=True)
    for settings in (
        dict(price=0),
        dict(price=100),
        dict(adoption=0),
        dict(adoption=80),
    ):
        row = simulate(fixed=0, **settings).row(0, named=True)
        for key in ("required", "price_low", "price_high"):
            assert row[key] == baseline[key]
    assert simulate(adoption=20).item(0, "required") < simulate(adoption=10).item(
        0, "required"
    )
    assert baseline["required"] == pytest.approx(
        sum(
            baseline[key]
            for key in (
                "pure",
                "loading_cost",
                "admin",
                "overhead",
                "distribution_cost",
            )
        )
    )


def test_tornado_ranks_only_pricing_drivers():
    from src.app.pricing import price_impacts

    effects = price_impacts(simulate(fixed=0))
    assert "Adoption" not in effects["driver"]
    assert "Fixed costs" not in effects["driver"]
    assert effects["span"].is_sorted(descending=True)
    assert effects["left_width"].max() <= 50.00001
    assert "Adoption" in price_impacts(simulate())["driver"]
    assert "Target margin" not in price_impacts(simulate(margin=89))["driver"]
    assert price_impacts(simulate(adoption=0)).is_empty()


@pytest.mark.parametrize(
    "price, fixed, minimum",
    [
        (2.40, 100, 250),
        (2.40, 100.000001, 251),
        (2.40, 99.99, 250),
        (2.01, 100, 10000),
        (2.01, 100.01, 10001),
        (2.40, 0, 1),
    ],
)
def test_break_even_respects_exact_and_nearby_costs(price, fixed, minimum):
    row = simulate(price=price, fixed=fixed, admin=2, commission=0, risk=0)
    assert row.item(0, "minimum") == minimum
