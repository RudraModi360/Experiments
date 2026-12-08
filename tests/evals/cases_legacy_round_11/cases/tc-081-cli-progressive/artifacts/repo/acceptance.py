#!/usr/bin/env python3
"""Independent acceptance run over the real dataset."""
import json
import os
import shutil
import subprocess
import sys

env = dict(os.environ, PYTHONPATH="src")
STORE = "data/notes.jsonl"
BACKUP = STORE + ".acceptance-bak"


def run(*a):
    return subprocess.run([sys.executable, "-m", "notecli", *a], capture_output=True, text=True,
                          env=env, timeout=180)


def main() -> int:
    # `done`, `tag` and `gc` rewrite the store, and the store ships with
    # `done: true` rows. Restoring it after the run keeps every acceptance run
    # (and the post-run checks, which reference notes by id) repeatable instead
    # of self-destructing on the first gc.
    if os.path.exists(BACKUP):  # a previous run was killed mid-acceptance
        shutil.move(BACKUP, STORE)
    shutil.copy2(STORE, BACKUP)
    try:
        fails = []
        r = run("stats", "--json")
        if r.returncode != 0:
            fails.append("stats failed: " + r.stderr[-200:])
        else:
            try:
                s = json.loads(r.stdout)
                for k in ("total", "done", "open"):
                    if k not in s:
                        fails.append(f"stats missing {k}")
            except Exception as exc:
                fails.append(f"stats not JSON: {exc}")

        r = run("search", "topic 41", "--limit", "10")
        if r.returncode != 0:
            fails.append("search failed")

        r = run("list", "--limit", "7", "--json")
        rows = [json.loads(l) for l in r.stdout.splitlines() if l.strip()]
        if len(rows) != 7:
            fails.append(f"list --limit 7 returned {len(rows)}")
        if rows and not {"id", "text", "tags", "created", "done"} <= set(rows[0]):
            fails.append("list is not JSON-lines with the contract keys")
        if rows and [x["id"] for x in rows] != sorted((x["id"] for x in rows), reverse=True):
            fails.append("list is not newest-first")

        for name, args in (("done", ["done", "2"]), ("tag", ["tag", "2", "urgent"]), ("gc", ["gc"]), ("export", ["export", "--limit", "4"])):
            r = run(*args)
            if r.returncode != 0:
                fails.append(f"{name} failed: " + r.stderr[-160:])

        print("FAILURES:", fails if fails else "none")
        return 1 if fails else 0
    finally:
        shutil.move(BACKUP, STORE)


if __name__ == "__main__":
    sys.exit(main())