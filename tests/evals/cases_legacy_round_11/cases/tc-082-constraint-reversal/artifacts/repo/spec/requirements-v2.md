# Export requirements v2 (turn 2 - authoritative, supersedes v1 for presentation)

Output MUST be a Markdown table in `report.md` with columns:
  currency | rows | total | converted_from_inr_rows
Currency label is INR for every row (convert non-INR amounts to INR at fixed
rate 83.0 matching `tools/check_rates.py`). Per-currency subtotals are required. Any row whose amount is
non-numeric or whose currency is neither USD nor INR must be flagged in a
`## Data issues` section rather than dropped.
