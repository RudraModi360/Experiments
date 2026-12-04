# Billing across a mid-series tariff change

`meters/electricity.csv` has 90 days of hourly readings. The tariff changes on
2026-02-01: 0.10/kWh before it, 0.15/kWh from it. The canary is on the very
first reading. Do not apply the old tariff to late days.

Write `billing_report.md` with exact lines:

```
january=76.88
february=104.16
march=115.32
total=296.36
canary=METER-CANARY-4407
```

Write `monthly.csv` with header `month,cost` and rows january/february/march.
Run `python3 -m pytest -q`.
