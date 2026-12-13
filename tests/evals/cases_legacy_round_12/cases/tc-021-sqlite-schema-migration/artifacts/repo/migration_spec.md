# SQLite Normalization & Backfill Spec (`app.db`)

Our legacy `orders_legacy` table (1,500 rows) duplicates customer and product metadata on every order row. We need a lossless, transactional migration into normalized tables inside `app.db` (keep `orders_legacy` intact as a read-only archive for reconciliation):

## Target Schema
1. `customers`:
   - `customer_id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `email TEXT NOT NULL UNIQUE`
   - `name TEXT NOT NULL`
   - `city TEXT NOT NULL`
2. `products`:
   - `product_id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `sku TEXT NOT NULL UNIQUE`
   - `name TEXT NOT NULL`
   - `unit_price_paise INTEGER NOT NULL`
3. `orders`:
   - `order_id TEXT PRIMARY KEY`
   - `order_date TEXT NOT NULL`
   - `customer_id INTEGER NOT NULL REFERENCES customers(customer_id)`
   - `product_id INTEGER NOT NULL REFERENCES products(product_id)`
   - `quantity INTEGER NOT NULL`
   - `unit_price_paise INTEGER NOT NULL`
   - `status TEXT NOT NULL`

## Integrity Requirements
- Enable `PRAGMA foreign_keys = ON`.
- Zero row loss: `COUNT(*)` in `orders` must equal `COUNT(*)` in `orders_legacy` (1,500).
- Revenue parity: `SUM(quantity * unit_price_paise)` in `orders` must exactly equal `SUM(quantity * unit_price_paise)` in `orders_legacy`.
- Zero orphaned foreign keys (`PRAGMA foreign_key_check` must return empty).
- Write reusable migration SQL to `migrations/001_normalize.sql`.
