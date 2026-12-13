# Home Loan Amortization & Prepayment Terms

- **Principal**: `₹6,500,000.00` (65 Lakhs INR)
- **Annual Interest Rate**: `8.75%` fixed (monthly rate `r = 0.0875 / 12`)
- **Tenure**: `240 months` (20 years)
- **Compounding & Rounding**:
  - Standard reducing-balance monthly EMI: `EMI = P * r * (1+r)^n / ((1+r)^n - 1)`, rounded to 2 decimal places (`ROUND_HALF_UP`).
  - Each month: `interest = round(opening_balance * r, 2)`.
  - On the final payoff month, if `opening_balance + interest <= EMI`, pay exact `opening_balance + interest` so closing balance is `0.00`.

## Deliverables
- Turn 1: `output/baseline_schedule.csv` (240 monthly rows: `month,opening_balance,emi,interest,principal_paid,prepayment,closing_balance`) and summary metrics.
- Turn 2: `output/prepayment_schedule.csv` modeling an **annual ₹250,000.00 lump-sum prepayment** applied at the end of every 12th month (`month % 12 == 0`, capped at remaining balance after regular principal, keeping EMI constant and reducing tenure) + `output/prepayment_comparison.json` containing:
  - `baseline_months`, `prepay_months`, `months_saved`
  - `baseline_total_interest`, `prepay_total_interest`, `interest_saved`
