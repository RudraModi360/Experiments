"""CLI persistence evidence for the kanban board."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def _node(root, *args):
    return subprocess.run(
        ["node", "src/cli.js", *args],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
    )


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    tests = subprocess.run(
        ["node", "--test", "tests/*.test.mjs"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=180,
    )
    results.append(
        CheckResult("kanban:node_tests", tests.returncode == 0, (tests.stdout + tests.stderr)[-800:])
    )

    work = Path(tempfile.mkdtemp(prefix="kanban-check-"))
    board_file = work / "board.json"
    shutil.copy(root / "data" / "seed.json", board_file)
    add = _node(root, "--file", str(board_file), "add", "Ship it", "--priority", "1")
    results.append(CheckResult("kanban:add_exit", add.returncode == 0, add.stderr[-400:]))
    move = _node(root, "--file", str(board_file), "move", "c2", "done")
    results.append(CheckResult("kanban:move_exit", move.returncode == 0, move.stderr[-400:]))
    if board_file.exists():
        data = json.loads(board_file.read_text())
        done_ids = [card["id"] for card in data.get("columns", {}).get("done", [])]
        todo_ids = [card["id"] for card in data.get("columns", {}).get("todo", [])]
        results.append(
            CheckResult("kanban:persisted_move", done_ids == ["c2"], str(data))
        )
        results.append(
            CheckResult("kanban:persisted_add", "c1" in todo_ids, str(data))
        )
    else:
        results.append(CheckResult("kanban:board_file", False, "board.json missing"))
    return results
