# Citi Bike insurance analytics · delivery plan

One integrated dashboard feature. Each package uses the same May 2025 through April 2026 source window. Verify each acceptance criterion before merging.

| Package | Dependency | Acceptance criteria |
| --- | --- | --- |
| 1. Navigation | Existing explorer | Portfolio Overview, Risk Analysis and Insurance Simulator are accessible with the keyboard. Switching preserves inputs and the existing map and time controls. Explorer filters never change annual prices. |
| 2. Portfolio | 1 | Load the monthly Parquet next to dashboard data or from an explicit path. Reject mismatched or duplicate periods and invalid denominators. Show annual trips, member trips, mean membership stock and estimated rides per member. Distinguish report counts from start records. Preserve the explorer without reports. |
| 3. Frequency | 2 | Display all twelve counts, trip denominators and rates per million, including zero reports. Divide annual totals, never average monthly rates. Identify the source and reporting limitations. |
| 4. Outcomes | 2, 3 | Deduplicate NYPD bicycle collisions. Compare citywide with mapped cells containing at least one trip start. Show sample sizes, injury counts, fatal cases and recorded vehicle fields. Estimate outcomes for the observed reports with marginal 95% Wilson intervals. Distinguish sampling uncertainty from transfer bias and empty samples from zeros. |
| 5. Pricing | 3, 4 | Model a fictional add-on using all documented reports. Expose Basic and Advanced controls, category payout probabilities and amounts, portfolio assumptions, fixed and variable costs, commission, loading and margin. Support reset and both geographies. Show required and proposed price, expected payouts, revenue, result and loss ratio. Reject invalid inputs and explain zero volume. |
| 6. Decision | 5 | Show the minimum whole policies and adoption for operating break-even at proposed price. Handle no positive contribution and unreachable targets. Compare one-at-a-time changes in exposure, severity, adoption and expenses against the current annual result. Verify analytical examples and edge cases. |

Poisson modeling, stochastic annual losses, machine learning and product eligibility rules beyond documented reports remain outside this release.
