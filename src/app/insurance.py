from json import dumps

from dash import Input, Output, ctx, dcc, html, no_update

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
    field_errors,
    price_impacts,
)

VIEWS = {
    "portfolio": "Portfolio Overview",
    "risk": "Risk Analysis",
    "pricing": "Insurance Simulator",
}
DEFAULT_VIEW = "portfolio"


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
                html.Label(
                    [
                        label,
                        html.Span(
                            id=f"error-{key}",
                            className="scenario-error",
                            **{"aria-live": "polite"},
                        ),
                    ],
                    htmlFor=f"input-{key}",
                ),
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
            html.P("Results update as you edit."),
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
            html.Div(price_interval(row), className="premium-interval"),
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
    return [
        premium(row),
        html.P(
            "Assumes independent samples of report frequency and NYPD outcomes. The interval holds usage, payments and costs fixed and excludes reporting and transfer bias."
        ),
        breakdown(row),
        sensitivity(scenarios),
    ]


def scenario_content(outcome):
    if isinstance(outcome, html.P):
        return None, [], outcome.children
    summary, *details = outcome
    return summary, details, ""


def portfolio_content(base, distribution, values):
    try:
        scenarios = economics(base, distribution, values)
    except ValueError as error:
        return html.P(str(error), role="alert")
    return portfolio_results(scenarios)


def portfolio_panel(base, distribution):
    estimates = portfolio_content(base, distribution, DEFAULTS)
    return html.Details(
        [
            html.Summary("Portfolio estimates and break-even"),
            html.P(
                "Retail price is a sales assumption. It affects portfolio results only. Estimates update as you edit."
            ),
            *inputs(RETAIL),
            html.P(id="portfolio-feedback", role="status"),
            html.Div(estimates, id="portfolio-estimates"),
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
    summary_cards, scenario_details, feedback = scenario_content(
        results(base, distributions[CITY], DEFAULTS)
    )
    app.layout = html.Main(
        [
            dcc.Location(id="view-location", refresh="callback-nav"),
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
                        options=[
                            {"label": label, "value": view}
                            for view, label in VIEWS.items()
                        ],
                        value=DEFAULT_VIEW,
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
                                    html.Div(summary_cards, id="scenario-summary"),
                                    html.P(feedback, id="scenario-feedback"),
                                ],
                                className="scenario-summary",
                                role="status",
                            ),
                            html.Div(
                                [
                                    controls(distributions),
                                    html.Div(
                                        [
                                            html.Div(
                                                scenario_details, id="scenario-results"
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


def selection_from_hash(fragment):
    view = (fragment or "").removeprefix("#")
    return view if view in VIEWS else DEFAULT_VIEW


def scenario_update(base, distribution, values, fields):
    errors_by_field = field_errors(values)
    errors = tuple(errors_by_field[key] for key in fields)
    if any(errors):
        return (
            no_update,
            no_update,
            "Results have not updated. Check the highlighted fields.",
            *errors,
        )
    summary, details, feedback = scenario_content(results(base, distribution, values))
    if feedback:
        return no_update, no_update, f"{feedback} Results have not updated.", *errors
    return summary, details, "", *errors


def portfolio_update(base, distribution, values):
    errors = field_errors(values)
    if any(errors.values()):
        return no_update, "Portfolio estimates have not updated. Check the highlighted fields.", errors["price"]
    outcome = portfolio_content(base, distribution, values)
    if isinstance(outcome, html.P):
        return no_update, f"{outcome.children} Portfolio estimates have not updated.", ""
    return outcome, "", ""


def register(app, base, distributions):
    @app.callback(
        Output("views", "value"),
        Output("view-location", "hash"),
        Input("views", "value"),
        Input("view-location", "hash"),
    )
    def switch(selected, fragment):
        if ctx.triggered_id == "views":
            view, updated_hash = selected, f"#{selected}"
        else:
            view, updated_hash = selection_from_hash(fragment), no_update
        return view, updated_hash

    app.clientside_callback(
        f"""
        function (selected) {{
            window.scrollTo(0, 0);
            return {dumps(list(VIEWS))}.map(view => view !== selected);
        }}
        """,
        *[Output(f"{view}-view", "hidden") for view in VIEWS],
        Input("views", "value"),
    )

    price_keys = [key for key in FIELDS if key not in RETAIL]
    pricing_inputs = [Input(f"input-{key}", "value") for key in price_keys]

    @app.callback(
        Output("scenario-summary", "children"),
        Output("scenario-results", "children"),
        Output("scenario-feedback", "children"),
        *[Output(f"error-{key}", "children") for key in price_keys],
        Input("geography", "value"),
        *pricing_inputs,
        prevent_initial_call=True,
    )
    def calculate(scope, *values):
        settings = DEFAULTS | dict(zip(price_keys, values, strict=True))
        return scenario_update(base, distributions[scope], settings, price_keys)

    @app.callback(
        Output("portfolio-estimates", "children"),
        Output("portfolio-feedback", "children"),
        Output("error-price", "children"),
        Input("geography", "value"),
        *pricing_inputs,
        Input("input-price", "value"),
        prevent_initial_call=True,
    )
    def estimate_portfolio(scope, *values):
        settings = dict(zip([*price_keys, "price"], values, strict=True))
        return portfolio_update(base, distributions[scope], settings)

    @app.callback(
        Output("geography", "value"),
        *[Output(f"input-{key}", "value") for key in FIELDS],
        Input("reset-assumptions", "n_clicks"),
        prevent_initial_call=True,
    )
    def reset(_):
        return CITY, *DEFAULTS.values()
