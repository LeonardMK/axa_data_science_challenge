from dash import Input, Output, dcc, html

from .evidence import CITY, outcomes, poisson_rate_interval, populations, portfolio
from .pricing import (
    ADVANCED,
    ALLOCATION,
    BASIC,
    COVER,
    DEFAULTS,
    FIELDS,
    RETAIL,
    economics,
    price_impacts,
)

VIEWS = ("Portfolio Overview", "Risk Analysis", "Insurance Simulator")


def cards(items):
    return html.Dl(
        [html.Div([html.Dt(key), html.Dd(value)]) for key, value in items],
        className="annual-cards",
    )


def table(headings, rows):
    return html.Div(
        html.Table(
            [
                html.Thead(html.Tr([html.Th(item, scope="col") for item in headings])),
                html.Tbody(
                    [html.Tr([html.Td(value) for value in row]) for row in rows]
                ),
            ]
        ),
        className="annual-table",
    )


def summary(base):
    row = base.row(0, named=True)
    return [
        html.H2("Annual membership portfolio"),
        cards(
            [
                ("Reported trips", f"{row['trips']:,}"),
                ("Annual member trips", f"{row['member_trips']:,}"),
                ("Estimated trips per member-year", f"{row['usage']:,.1f}"),
            ]
        ),
        html.P(
            "Citi Bike operating reports · Trips per member-year are estimated from monthly totals."
        ),
        html.H2("Trip explorer"),
        html.P(
            "Individual trip starts and NYPD collisions · Source totals can differ from operating reports. Filters below affect only this explorer."
        ),
    ]


def comparison(scope, distribution):
    sample = distribution.item(0, "n")
    if sample is None:
        return html.P(f"{scope} · No matching collisions")
    rows = [
        (
            label,
            f"{cases:,}",
            f"{share:.2%}",
            f"{estimate:.2f}",
            f"{low:.2f} – {high:.2f}",
        )
        for label, cases, _, share, estimate, low, high in distribution.iter_rows()
    ]
    return html.Section(
        [
            html.H3(f"{scope} · {sample:,.0f} NYPD collisions"),
            table(["Outcome", "Cases", "Share", "Citi Bike estimate", "95% CI"], rows),
        ]
    )


def risk_view(reports, base, distributions):
    row = base.row(0, named=True)
    low, high = poisson_rate_interval(base)
    monthly = reports.select(
        "report_month", "reported_crashes", "reported_trips", "rate"
    )
    rows = [
        (
            month,
            count,
            f"{trips:,}",
            f"{rate:.2f}",
            html.Meter(
                value=rate,
                min=0,
                max=monthly["rate"].max() or 1,
                title=f"{rate:.2f} per million",
            ),
        )
        for month, count, trips, rate in monthly.iter_rows()
    ]
    return [
        html.H2("Citi Bike · reported crashes"),
        html.P(
            f"{row['reports']:,} reports across {row['trips']:,} trips · {row['rate']:.2f} reports per million (95% Poisson score CI {low:.2f} – {high:.2f}). Reporting behaviour can change. Zero reports do not establish zero crashes."
        ),
        html.Div(
            [
                html.Section(
                    [
                        html.H3("Monthly operating reports"),
                        table(
                            ["Month", "Reports", "Trips", "Per million", "Rate"], rows
                        ),
                    ]
                ),
                html.Section(
                    [comparison(key, value) for key, value in distributions.items()]
                ),
            ],
            className="risk-columns",
        ),
        html.H2("How to read the projections"),
        html.P(
            f"Transfer assumption · Each share of police-recorded bicycle collisions is applied to {row['reports']:,} documented Citi Bike reports. The first four groups are exclusive, with deaths counted first. The last two indicators overlap. Vehicle fields identify involvement only."
        ),
        html.P(
            "Trip-start cells have at least one recorded start in the year. Routes are unknown. Only the citywide sample includes unmapped collisions. Neither sample identifies Citi Bike riders, liability or payouts."
        ),
        html.P(
            "Each 95% Wilson interval reflects sampling uncertainty in one transferred share with report volume held fixed. It excludes reporting bias and transfer error. Police records can miss solo falls. Projections are expected counts, not observed claims or prediction intervals."
        ),
    ]


def inputs(fields):
    return [
        html.Div(
            [
                html.Label(label, htmlFor=f"input-{key}"),
                dcc.Input(
                    id=f"input-{key}",
                    type="number",
                    min=0,
                    max=limit,
                    step="any",
                    value=value,
                    debounce=False,
                ),
            ],
            className="scenario-field",
        )
        for key, (label, value, limit) in fields.items()
    ]


def controls(scopes):
    return html.Section(
        [
            html.H2("Basic assumptions"),
            *inputs(BASIC),
            html.Details(
                [
                    html.Summary("Advanced assumptions"),
                    html.H3("Fixed cost allocation"),
                    html.P(
                        "Adoption affects the premium only when annual fixed costs are positive."
                    ),
                    *inputs(ALLOCATION),
                    html.H3("Exposure assumptions"),
                    html.P(
                        "100% means average member usage and system-wide risk. Reporting uplift increases the modeled number of reports."
                    ),
                    *inputs(ADVANCED),
                    html.H3("NYPD outcome sample"),
                    dcc.RadioItems(id="geography", options=list(scopes), value=CITY),
                    html.H3("Payouts per documented event"),
                    html.P(
                        "One combined payout per paid event. All values are illustrative assumptions."
                    ),
                    *inputs(COVER),
                ]
            ),
            html.Button("Reset assumptions", id="reset-assumptions", n_clicks=0),
        ],
        className="scenario-controls",
    )


def break_even(row):
    if row["minimum"] is None:
        return "No positive contribution per policy. Increasing adoption cannot generate a surplus."
    if row["threshold"] > 100:
        return f"Unreachable at this price · {row['minimum']:,.0f} policies would be needed."
    if row["minimum"] == 1:
        return f"Operating break-even starts with the first policy ({row['threshold']:.4f}% adoption)."
    return f"Operating break-even · {row['minimum']:,.0f} policies · {row['threshold']:.4f}% adoption to cover operating costs."


def money(value):
    if value is None:
        return "—"
    return f"−${abs(value):,.2f}" if value < 0 else f"${value:,.2f}"


def price_interval(row):
    if row["price_low"] is None:
        return "95% interval unavailable for this scenario."
    return f"Approx. 95% confidence interval · {money(row['price_low'])} – {money(row['price_high'])} per year"


def premium(row):
    return html.Section(
        [
            html.H3("Estimated annual premium per policy"),
            html.Div(money(row["required"]), className="premium-value"),
            html.Div(price_interval(row)),
            html.P(
                "Assumes independent samples of report frequency and NYPD outcomes. The interval holds usage, payments and costs fixed and excludes reporting and transfer bias."
            ),
        ],
        className="premium",
    )


def breakdown(row):
    return table(
        ["Estimated price per policy", "USD / year"],
        [
            ("Expected payouts", money(row["pure"])),
            ("Risk loading", money(row["loading_cost"])),
            ("Administration", money(row["admin"])),
            ("Allocated fixed costs", money(row["overhead"])),
            ("Commission and target margin", money(row["distribution_cost"])),
            ("Required annual premium", money(row["required"])),
        ],
    )


def impact_row(item):
    return html.Div(
        [
            html.Span(item["driver"]),
            html.Span(money(item["low"])),
            html.Div(
                [
                    html.Div(style={"width": f"{item['left_width']}%"}),
                    html.Div(style={"width": f"{item['right_width']}%"}),
                ],
                className="impact-axis",
            ),
            html.Span(money(item["high"])),
        ],
        className="impact-row",
    )


def sensitivity(scenarios):
    effects = price_impacts(scenarios)
    if effects.is_empty():
        return html.P("No price changes across the available scenarios.")
    return html.Section(
        [
            html.H3("Sensitivity · estimated change in annual premium"),
            html.P(
                "Each bar varies one assumption by ±20% relative to its current value. Payout size scales all payments. Probabilities are capped at 100%. Bars show the lowest and highest price changes in USD. Only factors with two valid scenarios and a price impact appear."
            ),
            html.Div(
                [impact_row(item) for item in effects.iter_rows(named=True)],
                className="impacts",
            ),
        ]
    )


def portfolio_results(scenarios):
    row = scenarios.row(0, named=True)
    ratio = "—" if row["loss_ratio"] is None else f"{row['loss_ratio']:.1f}%"
    variants = [
        (v["scenario"], money(v["required"]), money(v["result"]), money(v["delta"]))
        for v in scenarios.slice(1).iter_rows(named=True)
    ]
    return [
        html.P(
            f"Estimated at {row['adoption']:g}% adoption. Change adoption under Advanced assumptions."
        ),
        table(
            ["Estimated annual portfolio", "At assumed retail price"],
            [
                ("Policies", f"{row['policies']:,.1f}"),
                ("Paid events", f"{row['claims']:,.2f}"),
                ("Premium revenue", money(row["revenue"])),
                ("Payouts", money(row["losses"])),
                ("Loss ratio", ratio),
                ("Operating result", money(row["result"])),
            ],
        ),
        html.P(break_even(row)),
        html.P(
            "Operating result deducts payouts, commission, administration and fixed costs from revenue. Loading and margin are pricing targets."
        ),
        html.H3("Scenario estimates"),
        html.P(
            "Retail price stays fixed. Adoption and payout probabilities are capped at 100%. Invalid margin and commission combinations are omitted."
        ),
        table(["Change", "Premium", "Result", "Result change"], variants),
    ]


def results(base, distribution, values):
    try:
        scenarios = economics(base, distribution, values)
    except ValueError as error:
        return html.P(str(error), role="alert")
    row = scenarios.row(0, named=True)
    if row["required"] is None:
        return html.P(
            "Enter positive adoption under Advanced assumptions to allocate fixed costs.",
            role="alert",
        )
    return [premium(row), breakdown(row), sensitivity(scenarios)]


def portfolio_panel(base, distribution):
    return html.Details(
        [
            html.Summary("Portfolio estimates and break-even"),
            html.P(
                "Retail price is a sales assumption. It affects portfolio results only."
            ),
            *inputs(RETAIL),
            html.Div(
                portfolio_results(economics(base, distribution, DEFAULTS)),
                id="portfolio-estimates",
            ),
        ],
        className="portfolio-panel",
    )


def integrate(app, data, crashes, reports, explorer):
    base = portfolio(reports)
    distributions = {
        scope: outcomes(events, base.item(0, "reports"))
        for scope, events in populations(data, crashes).items()
    }
    explorer.className = "annual-explorer"
    app.title = "Bike Share Cover | Citi Bike Insurance Analytics"
    period = f"{reports.item(0, 'report_month')} – {reports.item(-1, 'report_month')}"
    app.layout = html.Main(
        [
            html.Header(
                html.Div(
                    [
                        html.P("Bike Share Cover", className="app-name"),
                        html.H1("Citi Bike Insurance Analytics"),
                        html.P(
                            f"New York City · {period} · Annual analysis",
                            className="page-subtitle",
                        ),
                    ],
                    className="page-width",
                ),
                className="page-header",
            ),
            html.Div(
                [
                    dcc.RadioItems(
                        id="views",
                        options=list(VIEWS),
                        value=VIEWS[0],
                        className="annual-nav",
                    ),
                    html.Section([*summary(base), explorer], id="portfolio-view"),
                    html.Section(
                        risk_view(reports, base, distributions),
                        id="risk-view",
                        hidden=True,
                    ),
                    html.Section(
                        [
                            html.H2("Protection Plus · annual scenario"),
                            html.P(
                                f"Fictional add-on for annual members. Uses all documented reports ({base.item(0, 'rate'):.2f} per million trips) and an estimated {base.item(0, 'usage'):.1f} trips per member-year. The assumed NYPD outcome mix may differ from actual claims. All inputs are illustrative assumptions."
                            ),
                            html.Div(
                                [
                                    controls(distributions),
                                    html.Div(
                                        [
                                            html.Div(
                                                results(
                                                    base, distributions[CITY], DEFAULTS
                                                ),
                                                id="scenario-results",
                                                role="status",
                                            ),
                                            portfolio_panel(base, distributions[CITY]),
                                        ]
                                    ),
                                ],
                                className="scenario-grid",
                            ),
                        ],
                        id="pricing-view",
                        hidden=True,
                    ),
                ],
                className="page-width page-body annual",
            ),
        ]
    )
    register(app, base, distributions)


def register(app, base, distributions):
    @app.callback(
        *[
            Output(f"{view}-view", "hidden")
            for view in ("portfolio", "risk", "pricing")
        ],
        Input("views", "value"),
        prevent_initial_call=True,
    )
    def switch(selected):
        return tuple(view != selected for view in VIEWS)

    price_keys = [key for key in FIELDS if key not in RETAIL]
    pricing_inputs = [Input(f"input-{key}", "value") for key in price_keys]

    @app.callback(
        Output("scenario-results", "children"),
        Input("geography", "value"),
        *pricing_inputs,
        prevent_initial_call=True,
    )
    def calculate(scope, *values):
        settings = DEFAULTS | dict(zip(price_keys, values, strict=True))
        return results(base, distributions[scope], settings)

    @app.callback(
        Output("portfolio-estimates", "children"),
        Input("geography", "value"),
        *pricing_inputs,
        Input("input-price", "value"),
        prevent_initial_call=True,
    )
    def estimate_portfolio(scope, *values):
        try:
            scenarios = economics(
                base,
                distributions[scope],
                dict(zip([*price_keys, "price"], values, strict=True)),
            )
        except ValueError as error:
            return html.P(str(error), role="alert")
        return portfolio_results(scenarios)

    @app.callback(
        Output("geography", "value"),
        *[Output(f"input-{key}", "value") for key in FIELDS],
        Input("reset-assumptions", "n_clicks"),
        prevent_initial_call=True,
    )
    def reset(_):
        return CITY, *DEFAULTS.values()
