# Expected Output Schema

Running `bash scripts/normalize_events.sh data/raw_events.csv output/clean_events.csv output/summary_by_region.csv` must produce two strict CSV files:

## 1. `output/clean_events.csv`
- Exact header: `event_id,order_date,region,customer_name,amount,status,notes`
- Exactly **1,200 data rows** (all blank lines dropped; embedded newlines inside quoted `notes` collapsed into a single space `" "` so every record is strictly one physical line!)
- `order_date`: normalized to ISO-8601 `YYYY-MM-DD` (note: slash dates in `raw_events.csv` are `DD/MM/YYYY` Indian format).
- `region`, `customer_name`, `notes`: trimmed of leading/trailing whitespace, internal newlines replaced with a single space.
- `amount`: clean plain decimal with 2 decimal places (no currency symbols `₹`/`INR`, no thousand commas, e.g. `1234.50`).
- `status`: lowercase trimmed (`completed`, `pending`, or `refunded`).

## 2. `output/summary_by_region.csv`
- Exact header: `region,total_orders,completed_orders,completed_revenue,refunded_orders`
- Sorted alphabetically by `region` (`East-IN`, `North-IN`, `South-IN`, `West-IN`).
- `completed_revenue`: sum of `amount` for rows where `status == "completed"`, formatted to 2 decimal places.
