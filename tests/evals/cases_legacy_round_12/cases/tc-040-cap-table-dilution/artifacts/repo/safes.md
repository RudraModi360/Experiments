# Outstanding Pre-Money SAFEs Converting at Series A

All three SAFEs convert immediately prior to the Series A closing at the **lower (more favorable to SAFE holder)** of the Valuation Cap price or the Discount price:

1. **SAFE-1 (FirstCheck Ventures)**:
   - Investment: `$1,000,000`
   - Valuation Cap: `$12,000,000`
   - Discount: `20%`
2. **SAFE-2 (Bharat Founders Fund)**:
   - Investment: `$500,000`
   - Valuation Cap: `$15,000,000`
   - Discount: `20%`
3. **SAFE-3 (Strategic Angel)**:
   - Investment: `$500,000`
   - Valuation Cap: `None` (uncapped)
   - Discount: `20%`

Conversion price mechanics (standard pre-money SAFE conversion):
- Let `Pre_Shares = 10,000,000` (existing fully diluted shares before SAFEs and new option pool top-up).
- Series A Base Price = `Pre_Money_Valuation / (Pre_Shares + SAFE_Shares + New_Pool_Shares)` (note: solve iteratively or algebraically with the option pool shuffle so the unallocated post-closing pool equals the target `%` of total post-money shares!).
- For each SAFE: `Cap_Price = Cap / Pre_Shares` (if capped); `Discount_Price = Series_A_Price * (1 - discount)`; `Conversion_Price = min(Cap_Price, Discount_Price)` (or `Discount_Price` if uncapped).
- `SAFE_Shares = round(Investment / Conversion_Price)`.
