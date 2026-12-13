# Fixed Asset Depreciation Schedule Policy (FY2026–FY2030, 5 Years)

Compare **Straight-Line Method (SLM)** vs **Written-Down Value (WDV)** across all 85 assets in `data/assets.csv` for Years 1–5 (`Y1`..`Y5`):

1. **SLM Annual Depreciation (Excel formula)**:
   - For Year `t` (`1..5`): `=IF(t <= useful_life_yrs, (cost_inr - salvage_value_inr) / useful_life_yrs, 0)` (note: IT Hardware has `useful_life_yrs = 3`, so Y4 and Y5 SLM depreciation MUST be `0`!).
2. **WDV Annual Depreciation (Excel formula)**:
   - Opening Book Value `OBV_1 = cost_inr`.
   - Annual WDV Depreciation `Dep_t = MAX(0, MIN(OBV_t * wdv_rate, OBV_t - salvage_value_inr))` so Closing Book Value NEVER drops below `salvage_value_inr`!
   - `OBV_{t+1} = OBV_t - Dep_t`.
3. **Workbook Structure (`output/depreciation_schedule.xlsx`)**:
   - `Asset_Register`: all 85 assets.
   - `SLM_Schedule`: 85 assets with live Excel formulas for `Y1..Y5` depreciation, `Total_5Yr_SLM`, and `Closing_NBV_SLM`.
   - `WDV_Schedule`: 85 assets with live Excel formulas for `Y1..Y5` WDV depreciation (respecting salvage floor), `Total_5Yr_WDV`, and `Closing_NBV_WDV`.
   - `Comparison_Summary`: rollup by `asset_class` (5 classes + `TOTAL`) via `SUMIFS` comparing 5-year SLM vs WDV depreciation and the `WDV_vs_SLM_Delta` (early tax-shield difference).
