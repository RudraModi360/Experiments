# FY2026 Multi-Tab Financial Model Specification (`output/fy2026_model.xlsx`)

Build a formula-driven 4-tab Excel workbook using `openpyxl`:

1. **Tab `Assumptions`**:
   - Cell `B2`: Active Scenario selector (`"Base"`, `"Upside"`, or `"Downside"`). Default `"Base"`.
   - Scenario Multiplier Table (`A5:C8`):
     - `Base`: Revenue Growth `1.00`, COGS Adjustment `1.00`
     - `Upside`: Revenue Growth `1.15`, COGS Adjustment `0.95`
     - `Downside`: Revenue Growth `0.85`, COGS Adjustment `1.08`
   - Active Revenue Multiplier (`B10`) & Active COGS Multiplier (`B11`) computed dynamically via Excel `IF` / `VLOOKUP` / `INDEX-MATCH` referencing `B2`!
   - Corporate Tax Rate (`B13`): `0.25`.

2. **Tab `Raw_Sales`**:
   - All 1,800 rows from `data/raw_sales.csv` (headers in Row 1, data in Rows 2..1801).

3. **Tab `Budget_Targets`**:
   - All 72 rows from `data/budget_targets.csv` (headers in Row 1, data in Rows 2..73).

4. **Tab `Summary`**:
   - Regional P&L table (one row per region across all 6 regions + a `TOTAL` row):
     - `Actual_Net_Revenue`: dynamic `=SUMIFS(Raw_Sales!$G$2:$G$1801, Raw_Sales!$C$2:$C$1801, A<r>, Raw_Sales!$I$2:$I$1801, "completed")`
     - `Actual_COGS`: dynamic `=SUMIFS(Raw_Sales!$H$2:$H$1801, Raw_Sales!$C$2:$C$1801, A<r>, Raw_Sales!$I$2:$I$1801, "completed")`
     - `Gross_Profit`: `=B<r>-C<r>`
     - `Gross_Margin_%`: `=IFERROR(D<r>/B<r>, 0)`
     - `Budget_Target`: dynamic `=SUMIFS(Budget_Targets!$C$2:$C$73, Budget_Targets!$B$2:$B$73, A<r>)`
     - `Attainment_%`: `=IFERROR(B<r>/F<r>, 0)`
     - `Scenario_Forecast_Revenue`: `=B<r>*Assumptions!$B$10`
     - `Scenario_Forecast_GP`: `=H<r>-(C<r>*Assumptions!$B$11)`
   - Zero hardcoded calculated numbers in `Summary`! Every metric must be a valid Excel formula.
