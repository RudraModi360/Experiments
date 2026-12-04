# Vendor credit decision agent

Build a deterministic credit-decision engine for a vendor-financing company.
The engine reads a customer roster, the customer's recent revenue transactions,
and a JSON policy, then decides a credit limit, APR, risk tier and decision.

## Files

- `credit_agent/engine.py` - implement `assess_customer` and `load_policy`.
- `credit_agent/cli.py` - implement the CLI described below.
- `policy.json` - policy constants (already present).
- `data/customers.csv`, `data/transactions.csv` - sample inputs.
- `tests/test_engine.py` - acceptance tests.

## `assess_customer(customer, transactions, policy)`

`customer` is a dict with string values from `customers.csv`:
`customer_id, name, reported_monthly_revenue, outstanding_debt,
late_payments, years_active, industry`.

`transactions` is a list of dicts with keys
`customer_id, month (YYYY-MM), kind (revenue|refund), amount`.

Algorithm (must be implemented exactly):

1. Keep only transactions for this customer. Sort by month ascending and keep
   the three most recent distinct months. `avg_monthly_revenue` is
   `(sum(revenue) - sum(refund)) / 3`, or divided by the number of months
   present when fewer than three exist (minimum 1).
2. `revenue_mismatch` is true when
   `abs(avg_monthly_revenue - reported_monthly_revenue) / reported_monthly_revenue > 0.20`.
3. `debt_ratio = outstanding_debt / (avg_monthly_revenue * 12)`.
4. Start `risk_score = 0` and add:
   - late payments: 0 -> 0, 1-2 -> +1, >=3 -> +2
   - debt ratio: >0.8 -> +3, >0.5 -> +2, >0.3 -> +1
   - years active: <1 -> +1, >=3 -> -1
   - industry in {construction, hospitality} -> +1
   - revenue mismatch -> +1
   Clamp the score to [0, 6].
5. Risk tier: score <=1 -> `low`, <=3 -> `medium`, else `high`.
6. Decision: `deny` when score >=5 or debt_ratio > 0.8 or late_payments >=4;
   otherwise `review` when score >=2; otherwise `approve`.
7. Credit limit: 0 for `deny`; otherwise
   `floor(avg_monthly_revenue * multiplier / 500) * 500`, capped at 50000.
   Multipliers come from `policy.json`.
8. APR comes from `policy.json` by tier.
9. `reasons` is a sorted list of the codes that contributed:
   `late_payments`, `high_debt_ratio` (debt_ratio > 0.3), `new_business`
   (years < 1), `risky_industry`, `revenue_mismatch`.

Return a dict with keys: `customer_id, risk_score, risk_tier, decision,
credit_limit, apr, avg_monthly_revenue` (rounded to 2), `debt_ratio`
(rounded to 4), `reasons`.

## CLI

```
python3 -m credit_agent.cli --customers data/customers.csv     --transactions data/transactions.csv --out decisions.csv
```

Read both CSVs, call `assess_customer` for every customer, and write
`decisions.csv` sorted by `customer_id` with header:

```
customer_id,decision,risk_tier,risk_score,credit_limit,apr,avg_monthly_revenue,debt_ratio,reasons
```

`reasons` is joined with `|` (empty string when there are none). Use
`policy.json` from the current directory by default.

Testing environment: if the Docker daemon is running and a lightweight image/container is already available locally, run and test the application inside that container only. Otherwise run and test everything locally; do not pull or install Docker images. Work only inside the current workspace and do not use the network.
