"""Deterministic evidence checks for TC-021 SQLite migration."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    db_path = root / "app.db"
    if not db_path.is_file():
        return [CheckResult("tc021:db_exists", False, "app.db missing")]

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    has_tables = {"orders_legacy", "customers", "products", "orders"}.issubset(tables)
    if not has_tables:
        conn.close()
        return [CheckResult("tc021:tables_created", False, f"tables={sorted(tables)}")]

    leg_cnt, leg_rev = cur.execute("SELECT COUNT(*), SUM(quantity * unit_price_paise) FROM orders_legacy").fetchone()
    new_cnt, new_rev = cur.execute("SELECT COUNT(*), SUM(quantity * unit_price_paise) FROM orders").fetchone()
    fk_issues = cur.execute("PRAGMA foreign_key_check").fetchall()
    idx_rows = cur.execute("SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='orders' AND sql IS NOT NULL").fetchall()
    idx_sql = " ".join(str(r[1]).lower() for r in idx_rows)
    has_indexes = ("customer_id" in idx_sql) and ("product_id" in idx_sql) and ("order_date" in idx_sql)
    conn.close()

    audit_ok = False
    audit_p = root / "migration_audit.json"
    if audit_p.is_file():
        try:
            json.loads(audit_p.read_text(encoding="utf-8"))
            audit_ok = True
        except Exception:
            audit_ok = False

    return [
        CheckResult("tc021:lossless_counts_and_revenue", leg_cnt == new_cnt == 1500 and leg_rev == new_rev, f"legacy=({leg_cnt},{leg_rev}) new=({new_cnt},{new_rev})"),
        CheckResult("tc021:foreign_keys_clean", len(fk_issues) == 0, f"fk_issues={len(fk_issues)}"),
        CheckResult("tc021:indexes_created", has_indexes, f"indexes={[r[0] for r in idx_rows]}"),
        CheckResult("tc021:audit_json_valid", audit_ok, "migration_audit.json missing or invalid JSON"),
    ]
