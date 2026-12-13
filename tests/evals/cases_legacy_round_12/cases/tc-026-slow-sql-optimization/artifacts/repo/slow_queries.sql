-- Slow dashboard query: monthly enterprise invoice_paid revenue by region
-- Problems:
-- 1. strftime('%Y-%m', e.created_at) prevents index range scans on created_at!
-- 2. Missing composite index on events(event_type, status, created_at, account_id)
-- 3. Missing index on accounts(plan, region)
SELECT
    a.region,
    COUNT(*) AS paid_events,
    SUM(e.amount_cents) AS total_cents
FROM events e
JOIN accounts a ON a.account_id = e.account_id
WHERE e.event_type = 'invoice_paid'
  AND e.status = 'ok'
  AND strftime('%Y-%m', e.created_at) = '2026-06'
  AND a.plan = 'enterprise'
GROUP BY a.region
ORDER BY total_cents DESC;
