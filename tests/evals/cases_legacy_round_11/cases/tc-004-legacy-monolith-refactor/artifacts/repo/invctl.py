#!/usr/bin/env python3
"""invctl.py - Legacy Warehouse Inventory CLI Monolith.

Originally written as a single-file ops tool for warehouse VAD-01.
Supports subcommands:
  - list       : List inventory items with optional --category / --active-only / --sort
  - get        : Fetch a single SKU record by --sku
  - add        : Add a new SKU record
  - adjust     : Adjust quantity (+/- delta) for an existing SKU
  - low-stock  : Report active items at or below reorder_point
  - value      : Compute total inventory valuation grouped by category
  - audit      : Validate warehouse data integrity (duplicates, negatives, schema)
  - export     : Export filtered records to CSV

Exit codes (strictly enforced by downstream cron jobs):
  0 = success
  1 = runtime / domain error (SKU not found, duplicate SKU, insufficient stock, audit errors)
  2 = CLI argument / usage error
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path
from typing import Any

DEFAULT_DB = Path("data/warehouse.json")

REQUIRED_FIELDS = (
    "sku",
    "name",
    "category",
    "location",
    "quantity",
    "reorder_point",
    "unit_cost",
    "active",
)

VALID_SORT_FIELDS = ("sku", "name", "category", "quantity", "unit_cost")


class InventoryError(Exception):
    """Domain error mapped to exit code 1."""


def load_database(db_path: Path) -> dict[str, Any]:
    if not db_path.exists():
        raise InventoryError(f"Database file not found: {db_path}")
    try:
        raw = json.loads(db_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InventoryError(f"Corrupt JSON database {db_path}: {exc}") from exc
    if not isinstance(raw, dict) or "items" not in raw or not isinstance(raw["items"], list):
        raise InventoryError("Invalid database structure: expected top-level 'items' list")
    return raw


def save_database(db_path: Path, data: dict[str, Any]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(db_path)


def find_sku_index(items: list[dict[str, Any]], sku: str) -> int:
    target = sku.strip().upper()
    for idx, item in enumerate(items):
        if str(item.get("sku", "")).strip().upper() == target:
            return idx
    return -1


def validate_item_schema(item: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    for key in REQUIRED_FIELDS:
        if key not in item:
            problems.append(f"missing field '{key}'")
    if "quantity" in item:
        if not isinstance(item["quantity"], int) or isinstance(item["quantity"], bool):
            problems.append("quantity must be an integer")
        elif item["quantity"] < 0:
            problems.append(f"negative quantity ({item['quantity']})")
    if "reorder_point" in item:
        if not isinstance(item["reorder_point"], int) or item["reorder_point"] < 0:
            problems.append("reorder_point must be a non-negative integer")
    if "unit_cost" in item:
        if not isinstance(item["unit_cost"], (int, float)) or isinstance(item["unit_cost"], bool):
            problems.append("unit_cost must be numeric")
        elif item["unit_cost"] < 0:
            problems.append(f"negative unit_cost ({item['unit_cost']})")
    if "active" in item and not isinstance(item["active"], bool):
        problems.append("active must be boolean")
    return problems


def format_table(rows: list[dict[str, Any]], columns: list[tuple[str, str]]) -> str:
    if not rows:
        return "(no matching items)"
    widths: list[int] = []
    for key, title in columns:
        max_len = len(title)
        for row in rows:
            val = str(row.get(key, ""))
            if len(val) > max_len:
                max_len = len(val)
        widths.append(max_len)

    header = "  ".join(title.ljust(w) for (_, title), w in zip(columns, widths))
    sep = "  ".join("-" * w for w in widths)
    lines = [header, sep]
    for row in rows:
        line = "  ".join(str(row.get(key, "")).ljust(w) for (key, _), w in zip(columns, widths))
        lines.append(line)
    return "\n".join(lines)


def format_currency(amount: float) -> str:
    return f"{amount:,.2f}"


def cmd_list(args: argparse.Namespace) -> int:
    data = load_database(Path(args.db))
    items = list(data["items"])
    if args.category:
        cat = args.category.strip().lower()
        items = [i for i in items if str(i.get("category", "")).lower() == cat]
    if args.location:
        loc = args.location.strip().upper()
        items = [i for i in items if str(i.get("location", "")).upper() == loc]
    if args.active_only:
        items = [i for i in items if i.get("active") is True]
    if args.search:
        q = args.search.strip().lower()
        items = [
            i for i in items
            if q in str(i.get("sku", "")).lower() or q in str(i.get("name", "")).lower()
        ]

    sort_key = args.sort
    items.sort(key=lambda x: x.get(sort_key, ""), reverse=args.desc)
    if args.limit is not None:
        if args.limit < 0:
            raise InventoryError("--limit must be non-negative")
        items = items[: args.limit]

    if args.format == "json":
        print(json.dumps({"count": len(items), "items": items}, indent=2))
    else:
        cols = [
            ("sku", "SKU"),
            ("name", "NAME"),
            ("category", "CATEGORY"),
            ("location", "LOC"),
            ("quantity", "QTY"),
            ("reorder_point", "REORDER"),
            ("unit_cost", "UNIT_COST"),
        ]
        print(format_table(items, cols))
    return 0


def cmd_get(args: argparse.Namespace) -> int:
    data = load_database(Path(args.db))
    idx = find_sku_index(data["items"], args.sku)
    if idx < 0:
        raise InventoryError(f"SKU not found: {args.sku}")
    item = data["items"][idx]
    if args.format == "json":
        print(json.dumps(item, indent=2))
    else:
        for k in REQUIRED_FIELDS:
            print(f"{k}: {item.get(k)}")
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    db_path = Path(args.db)
    data = load_database(db_path)
    if find_sku_index(data["items"], args.sku) >= 0:
        raise InventoryError(f"Duplicate SKU already exists: {args.sku}")
    if args.quantity < 0:
        raise InventoryError("Initial quantity cannot be negative")
    if args.reorder_point < 0:
        raise InventoryError("Reorder point cannot be negative")
    if args.unit_cost < 0:
        raise InventoryError("Unit cost cannot be negative")

    record = {
        "sku": args.sku.strip().upper(),
        "name": args.name.strip(),
        "category": args.category.strip().lower(),
        "location": args.location.strip().upper(),
        "quantity": int(args.quantity),
        "reorder_point": int(args.reorder_point),
        "unit_cost": round(float(args.unit_cost), 2),
        "active": not args.inactive,
    }
    problems = validate_item_schema(record)
    if problems:
        raise InventoryError("Invalid item: " + "; ".join(problems))

    data["items"].append(record)
    save_database(db_path, data)
    if args.format == "json":
        print(json.dumps({"status": "created", "item": record}, indent=2))
    else:
        print(f"Created SKU {record['sku']} (qty={record['quantity']})")
    return 0


def cmd_adjust(args: argparse.Namespace) -> int:
    db_path = Path(args.db)
    data = load_database(db_path)
    idx = find_sku_index(data["items"], args.sku)
    if idx < 0:
        raise InventoryError(f"SKU not found: {args.sku}")
    item = data["items"][idx]
    old_qty = int(item["quantity"])
    new_qty = old_qty + int(args.delta)
    if new_qty < 0:
        raise InventoryError(
            f"Insufficient stock for {item['sku']}: current={old_qty}, delta={args.delta}"
        )
    item["quantity"] = new_qty
    save_database(db_path, data)
    if args.format == "json":
        print(
            json.dumps(
                {
                    "status": "adjusted",
                    "sku": item["sku"],
                    "previous_quantity": old_qty,
                    "new_quantity": new_qty,
                    "delta": int(args.delta),
                },
                indent=2,
            )
        )
    else:
        print(f"Adjusted {item['sku']}: {old_qty} -> {new_qty} ({args.delta:+d})")
    return 0


def cmd_low_stock(args: argparse.Namespace) -> int:
    data = load_database(Path(args.db))
    flagged: list[dict[str, Any]] = []
    for item in data["items"]:
        if not args.include_inactive and not item.get("active", True):
            continue
        threshold = args.threshold if args.threshold is not None else int(item["reorder_point"])
        if int(item["quantity"]) <= threshold:
            entry = dict(item)
            entry["deficit"] = max(0, int(item["reorder_point"]) - int(item["quantity"]))
            flagged.append(entry)
    flagged.sort(key=lambda x: (x["quantity"], x["sku"]))

    if args.format == "json":
        print(json.dumps({"count": len(flagged), "items": flagged}, indent=2))
    else:
        cols = [
            ("sku", "SKU"),
            ("name", "NAME"),
            ("quantity", "QTY"),
            ("reorder_point", "REORDER"),
            ("deficit", "DEFICIT"),
            ("location", "LOC"),
        ]
        print(format_table(flagged, cols))
    return 0


def cmd_value(args: argparse.Namespace) -> int:
    data = load_database(Path(args.db))
    by_cat: dict[str, dict[str, Any]] = {}
    grand_units = 0
    grand_value = 0.0
    for item in data["items"]:
        if args.active_only and not item.get("active", True):
            continue
        cat = str(item["category"])
        qty = int(item["quantity"])
        val = round(qty * float(item["unit_cost"]), 2)
        bucket = by_cat.setdefault(cat, {"category": cat, "sku_count": 0, "units": 0, "total_value": 0.0})
        bucket["sku_count"] += 1
        bucket["units"] += qty
        bucket["total_value"] = round(bucket["total_value"] + val, 2)
        grand_units += qty
        grand_value = round(grand_value + val, 2)

    rows = sorted(by_cat.values(), key=lambda r: r["category"])
    if args.format == "json":
        print(
            json.dumps(
                {
                    "warehouse": data.get("warehouse", "UNKNOWN"),
                    "total_units": grand_units,
                    "total_value": grand_value,
                    "by_category": rows,
                },
                indent=2,
            )
        )
    else:
        display_rows = [
            {
                "category": r["category"],
                "sku_count": r["sku_count"],
                "units": r["units"],
                "total_value": format_currency(r["total_value"]),
            }
            for r in rows
        ]
        print(
            format_table(
                display_rows,
                [
                    ("category", "CATEGORY"),
                    ("sku_count", "SKUS"),
                    ("units", "UNITS"),
                    ("total_value", "VALUE"),
                ],
            )
        )
        print(f"\nTOTAL UNITS: {grand_units}  TOTAL VALUE: {format_currency(grand_value)}")
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    data = load_database(Path(args.db))
    seen_skus: set[str] = set()
    issues: list[dict[str, Any]] = []
    for idx, item in enumerate(data["items"]):
        sku = str(item.get("sku", "")).strip().upper()
        if not sku:
            issues.append({"index": idx, "sku": "", "error": "empty SKU"})
        elif sku in seen_skus:
            issues.append({"index": idx, "sku": sku, "error": "duplicate SKU"})
        else:
            seen_skus.add(sku)
        for prob in validate_item_schema(item):
            issues.append({"index": idx, "sku": sku, "error": prob})

    if args.format == "json":
        print(json.dumps({"ok": len(issues) == 0, "issue_count": len(issues), "issues": issues}, indent=2))
    else:
        if not issues:
            print(f"Audit passed: {len(data['items'])} records checked, 0 issues.")
        else:
            for iss in issues:
                print(f"[index={iss['index']} sku={iss['sku']}] {iss['error']}")
    return 0 if not issues else 1


def cmd_export(args: argparse.Namespace) -> int:
    data = load_database(Path(args.db))
    items = list(data["items"])
    if args.category:
        cat = args.category.strip().lower()
        items = [i for i in items if str(i.get("category", "")).lower() == cat]
    if args.active_only:
        items = [i for i in items if i.get("active") is True]

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(REQUIRED_FIELDS))
    writer.writeheader()
    for item in items:
        writer.writerow({k: item.get(k, "") for k in REQUIRED_FIELDS})
    csv_text = buf.getvalue()

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(csv_text, encoding="utf-8")
        if args.format == "json":
            print(json.dumps({"status": "exported", "rows": len(items), "output": str(out_path)}))
        else:
            print(f"Exported {len(items)} rows to {out_path}")
    else:
        sys.stdout.write(csv_text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="invctl",
        description="Warehouse inventory management CLI",
    )
    parser.add_argument("--db", default=str(DEFAULT_DB), help="Path to warehouse JSON database")
    parser.add_argument(
        "--format",
        choices=("table", "json"),
        default="table",
        help="Output format (table or json)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List inventory records")
    p_list.add_argument("--category", help="Filter by category")
    p_list.add_argument("--location", help="Filter by bin location")
    p_list.add_argument("--active-only", action="store_true", help="Only active SKUs")
    p_list.add_argument("--search", help="Substring search across SKU and name")
    p_list.add_argument("--sort", choices=VALID_SORT_FIELDS, default="sku")
    p_list.add_argument("--desc", action="store_true")
    p_list.add_argument("--limit", type=int)
    p_list.set_defaults(func=cmd_list)

    p_get = sub.add_parser("get", help="Get one SKU")
    p_get.add_argument("--sku", required=True)
    p_get.set_defaults(func=cmd_get)

    p_add = sub.add_parser("add", help="Add a new SKU")
    p_add.add_argument("--sku", required=True)
    p_add.add_argument("--name", required=True)
    p_add.add_argument("--category", required=True)
    p_add.add_argument("--location", required=True)
    p_add.add_argument("--quantity", type=int, required=True)
    p_add.add_argument("--reorder-point", type=int, default=10)
    p_add.add_argument("--unit-cost", type=float, required=True)
    p_add.add_argument("--inactive", action="store_true")
    p_add.set_defaults(func=cmd_add)

    p_adj = sub.add_parser("adjust", help="Adjust SKU stock quantity")
    p_adj.add_argument("--sku", required=True)
    p_adj.add_argument("--delta", type=int, required=True)
    p_adj.set_defaults(func=cmd_adjust)

    p_low = sub.add_parser("low-stock", help="List low-stock SKUs")
    p_low.add_argument("--threshold", type=int, default=None)
    p_low.add_argument("--include-inactive", action="store_true")
    p_low.set_defaults(func=cmd_low_stock)

    p_val = sub.add_parser("value", help="Compute inventory valuation")
    p_val.add_argument("--active-only", action="store_true")
    p_val.set_defaults(func=cmd_value)

    p_aud = sub.add_parser("audit", help="Audit database integrity")
    p_aud.set_defaults(func=cmd_audit)

    p_exp = sub.add_parser("export", help="Export inventory to CSV")
    p_exp.add_argument("--category", help="Filter by category")
    p_exp.add_argument("--active-only", action="store_true")
    p_exp.add_argument("--output", help="Destination CSV path (defaults to stdout)")
    p_exp.set_defaults(func=cmd_export)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except InventoryError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
