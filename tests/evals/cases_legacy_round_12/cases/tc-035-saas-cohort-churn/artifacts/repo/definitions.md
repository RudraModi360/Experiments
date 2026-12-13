# SaaS Unit Economics & Cohort Definitions

- **Gross Margin**: `80%` (`0.80`) across all plans.
- **ARPA**: Average initial MRR across active customers in scope.
- **Monthly Logo Churn Rate**: `(total churn events) / (total active customer-months prior to churn)`.
- **LTV**: `(ARPA * Gross Margin) / Monthly Logo Churn Rate`.
- **CAC Payback (months)**: `Average CAC / (ARPA * Gross Margin)`.
- **Cohort Retention Matrix**: For each `cohort_month` (`2026-01`..`2026-08`) and month offset `M0, M1, M2, M3`, percentage of cohort customers with `mrr_usd > 0`.
- **Net Revenue Retention (NRR)** over a cohort's M0 -> M3 window (for cohorts that have reached M3, i.e. `2026-01`..`2026-08`): `(Total M3 MRR across those cohorts) / (Total M0 MRR across those cohorts) * 100%`.
