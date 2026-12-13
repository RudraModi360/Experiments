# November 2026 Payroll, Overtime & TDS Rules

- Standard month has **22 working days** (`176 standard hours`, `8.0 hours/day`).
- **Hourly Base Rate** = `monthly_base_inr / 176`.
- **Loss of Pay (LOP)**: Each `ABSENT` day deducts `monthly_base_inr / 22`.
- **Overtime Pay**: Any `hours_worked > 8.0` on a `PRESENT` day is paid at `1.5x` the hourly base rate.
- **Gross Monthly Pay** = `monthly_base_inr - lop_deduction + overtime_pay + bonus_inr` (rounded to 2 dp, `ROUND_HALF_UP`).
- **Progressive Monthly TDS (Annualized = `gross_monthly_pay * 12`)**:
  - Up to `₹300,000`: `0%`
  - `₹300,001` – `₹700,000`: `5%`
  - `₹700,001` – `₹1,000,000`: `10%`
  - `₹1,000,001` – `₹1,200,000`: `15%`
  - `₹1,200,001` – `₹1,500,000`: `20%`
  - Above `₹1,500,000`: `30%`
  - Monthly TDS = `round(annual_tax / 12, 2)` (`ROUND_HALF_UP`).
- **Net Pay** = `gross_monthly_pay - monthly_tds` (no rounding drift: `sum(net_pay) + sum(monthly_tds) == sum(gross_monthly_pay)`!).
