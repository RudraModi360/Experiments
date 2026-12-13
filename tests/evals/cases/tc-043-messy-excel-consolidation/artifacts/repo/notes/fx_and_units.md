# Regional Q3 Workbook Normalization Rules

Each of the 4 regional tabs in `regional_q3.xlsx` was submitted by a different regional manager with inconsistent headers and units:
- `North_Q3`: `Rev_INR` is already in **plain INR** (`1x`).
- `South_Q3`: `Revenue_Lakhs` is in **INR Lakhs** (multiply by `100,000` to get plain INR!).
- `West_Q3`: `Sales_K_INR` is in **thousands of INR** (multiply by `1,000` to get plain INR!).
- `East_Q3`: `Amount_USD` is in **US Dollars** (multiply by fixed Q3 rate `84.00 INR/USD`!).

## Cleanup Traps to Handle
- Ignore any `SUBTOTAL` / `TOTAL` summary row at the bottom of a tab so you don't double-count!
- Ignore blank spacer rows.
- Normalize dates to ISO `YYYY-MM-DD`.
- Canonical columns for `Consolidated_Q3` and `output/clean_q3_consolidated.csv`:
  `record_id,region,txn_date,account_name,product_line,revenue_inr,units`
