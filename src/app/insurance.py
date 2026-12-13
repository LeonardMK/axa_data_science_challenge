from dash import Input, Output, dcc, html

from .evidence import CITY, outcomes, poisson_rate_interval, populations, portfolio
from .pricing import ADVANCED, BASIC, COVER, DEFAULTS, FIELDS, economics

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
                ("Mean membership stock", f"{row['members']:,.0f}"),
                ("Estimated trips per member-year", f"{row['usage']:,.1f}"),
            ]
        ),
        html.P(
            "Citi Bike operating reports · Annual usage is estimated from member trips divided by mean monthly membership stock. Members can change during the year."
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
            table(["Outcome", "Cases", "Share", "Projected", "95% CI"], rows),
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
            f"Each share of police-recorded bicycle collisions is applied to {row['reports']:,} documented Citi Bike reports. The first four groups are exclusive, with deaths counted first. The last two indicators overlap. Vehicle fields identify involvement only."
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
            html.H2("Basic"),
            *inputs(BASIC),
            html.Details(
                [
                    html.Summary("Advanced"),
                    html.H3("NYPD outcome sample"),
                    dcc.RadioItems(id="geography", options=list(scopes), value=CITY),
                    *inputs(ADVANCED),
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
    return "—" if value is None else f"${value:,.2f}"


def price_interval(row):
    if row["price_low"] is None:
        return "95% price interval unavailable without positive report volume, assumed mean payment and enrollment."
    return f"Approx. 95% CI for required price · {money(row['price_low'])} – {money(row['price_high'])} per year"


def results(base, distribution, values):
    try:
        scenarios = economics(base, distribution, values)
    except ValueError as error:
        return html.P(str(error), role="alert")
    row = scenarios.row(0, named=True)
    ratio = "—" if row["loss_ratio"] is None else f"{row['loss_ratio']:.1f}%"
    variants = [
        (v["scenario"], money(v["required"]), money(v["result"]), money(v["delta"]))
        for v in scenarios.slice(1).iter_rows(named=True)
    ]
    return [
        cards(
            [
                ("Required annual price", money(row["required"])),
                ("Retail price", money(row["price"])),
                ("Expected policies", f"{row['policies']:,.1f}"),
                ("Annual result", money(row["result"])),
            ]
        ),
        html.P(price_interval(row), className="decision"),
        html.P(
            "Includes statistical uncertainty in the report rate and NYPD outcome mix, assuming independent samples. Usage, payouts and costs are fixed. Reporting and transfer bias are excluded. This interval does not predict next year’s losses."
        ),
        html.P(
            (
                "No policies at zero adoption. A required price is unavailable. "
                if not row["policies"]
                else ""
            )
            + break_even(row)
        ),
        html.H3("Annual economics · USD"),
        table(
            ["Portfolio", "At retail price", "Per policy", "At target price"],
            [
                (
                    "Expected paid events",
                    f"{row['claims']:,.2f}",
                    "Expected losses",
                    money(row["pure"]),
                ),
                (
                    "Premium revenue",
                    money(row["revenue"]),
                    "Risk loading",
                    money(row["loading_cost"]),
                ),
                (
                    "Expected payouts",
                    money(row["losses"]),
                    "Administration",
                    money(row["admin"]),
                ),
                ("Loss ratio", ratio, "Allocated fixed cost", money(row["overhead"])),
            ],
        ),
        html.P(
            "Required price includes loading, commission and target margin. Operating result deducts payouts, commission, administration and fixed costs from revenue. Loading and target profit are pricing goals."
        ),
        html.H3("Sensitivity · price and annual result"),
        html.P(
            "One relative change at a time, holding retail price fixed. Adoption is capped at 100%."
        ),
        table(["Change", "Required price", "Result", "Result change"], variants),
    ]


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
                                f"Fictional add-on for annual members. Uses all documented reports ({base.item(0, 'rate'):.2f} per million trips) and {base.item(0, 'usage'):.1f} trips per member-year. The assumed NYPD outcome mix may differ from actual claims. Inputs are illustrative."
                            ),
                            html.Div(
                                [
                                    controls(distributions),
                                    html.Div(
                                        results(base, distributions[CITY], DEFAULTS),
                                        id="scenario-results",
                                        role="status",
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

    @app.callback(
        Output("scenario-results", "children"),
        Input("geography", "value"),
        *[Input(f"input-{key}", "value") for key in FIELDS],
        prevent_initial_call=True,
    )
    def calculate(scope, *values):
        return results(
            base, distributions[scope], dict(zip(FIELDS, values, strict=True))
        )

    @app.callback(
        Output("geography", "value"),
        *[Output(f"input-{key}", "value") for key in FIELDS],
        Input("reset-assumptions", "n_clicks"),
        prevent_initial_call=True,
    )
    def reset(_):
        return CITY, *DEFAULTS.values()
