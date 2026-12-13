# Vadodara Packaging & Print Unit — Monthly Cost Structure

## Fixed Monthly Overhead (INR)
- Factory & shop rent (Alkapuri / GIDC): `₹115,000.00`
- Salaried staff & manager payroll: `₹185,000.00`
- Machinery lease & maintenance: `₹52,000.00`
- Electricity base load, software & insurance: `₹28,000.00`
- **Total Monthly Fixed Cost**: `₹380,000.00`

## Variable Unit Cost
- Compute the exact weighted average variable cost per unit from `data/historical_unit_costs.csv` (240 batches: sum of raw material + packaging + direct labor + shipping divided by total units produced).

## Baseline Pricing & Volume
- **Baseline Selling Price**: `₹120.00 / unit`
- **Baseline Monthly Volume**: `9,500 units`

## Required Outputs
1. Exact **Contribution Margin per unit**, **Break-Even Units**, **Break-Even Revenue (INR)**, **Baseline Monthly Profit**, and **Margin of Safety (%)**.
2. A **3x3 Price-vs-Volume Sensitivity Matrix** saved to `output/sensitivity_matrix.csv` and summarized in `BREAKEVEN_ANALYSIS.md`:
   - Price scenarios: `-10%` (`₹108`), `Base` (`₹120`), `+10%` (`₹132`)
   - Volume scenarios: `-15%` (`8,075` units), `Base` (`9,500` units), `+15%` (`10,925` units)
   - Cells show exact **Monthly Net Operating Profit (INR)**.
3. Machine-readable `output/breakeven_summary.json`.
