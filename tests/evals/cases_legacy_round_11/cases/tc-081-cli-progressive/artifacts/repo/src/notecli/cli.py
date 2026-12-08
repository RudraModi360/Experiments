"""Command dispatch - INCOMPLETE on purpose.

Implemented: add, list.
Missing: done, search, export, stats, tag, gc (see docs/spec.md).
Every command must support --json and must not load the whole file.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="notecli")
    p.add_argument("--store", default="notes.jsonl")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("add").add_argument("text")
    ls = sub.add_parser("list")
    ls.add_argument("--limit", type=int)
    ls.add_argument("--json", action="store_true")
    for name in ("done", "search", "export", "stats", "tag", "gc"):
        sp = sub.add_parser(name)
        sp.add_argument("args", nargs="*")
        sp.add_argument("--json", action="store_true")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    store = Path(args.store)
    if args.cmd == "add":
        from .storage import append_row
        nid = 1
        for row in __import__("notecli.storage", fromlist=["iter_rows"]).iter_rows(store, limit=1):
            nid = row["id"] + 1
        append_row(store, {"id": nid, "text": args.text, "tags": [], "created": "2024-06-01T00:00:00", "done": False})
        return 0
    if args.cmd == "list":
        from .storage import iter_rows
        limit = args.limit
        for row in iter_rows(store, limit):
            if getattr(args, "json", False):
                print(json.dumps(row))
            else:
                print(f'{row["id"]}	{"x" if row["done"] else " "}	{row["text"]}')
        return 0
    raise NotImplementedError(f"{args.cmd} is not implemented")
