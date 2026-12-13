# Customer Net Revenue Join Specification

Join `data/customers.csv` (650 rows), `data/orders.csv` (1,800 rows), and `data/refunds.csv` (320 rows) into `output/customer_net_revenue.csv`:

1. **Deduplicate `customers.csv`** by `customer_id`, keeping ONLY the row with the **latest `updated_at`** timestamp (600 unique customers).
2. **Aggregate `orders.csv`** and **`refunds.csv`** per customer (note: an order can have 0, 1, or multiple refunds; sum all refunds linked via `order_id` without double-counting `gross_amount`!).
3. **Output columns** (exact header, sorted ascending by `customer_id`):
   `customer_id,company_name,email,region,tier,order_count,gross_revenue,total_refunds,net_revenue`
4. Format `gross_revenue`, `total_refunds`, and `net_revenue` (`gross_revenue - total_refunds`) to 2 decimal places.
