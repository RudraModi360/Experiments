# Expense Budget vs. Actuals Variance Rules

- All rows are **Expense** accounts:
  - `Variance_USD = Actual_USD - Budget_USD` (positive = Over Budget / Unfavorable; negative = Under Budget / Favorable).
  - `Variance_% = IFERROR((Actual_USD - Budget_USD) / Budget_USD, 0)`.
- Initial Turn 1 threshold: flag `> +10%` as `OVER_BUDGET`, `< -10%` as `UNDER_BUDGET`, else `ON_TRACK`.
- Turn 2 tightened threshold (applies to `Dept_Rollup` tab): `Engineering` and `Marketing` tightened to `±5%`; all other departments stay `±10%`.
