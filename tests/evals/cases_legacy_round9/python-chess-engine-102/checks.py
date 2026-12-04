"""Independent perft evidence for the chess engine."""

import subprocess
import sys
from pathlib import Path

from tests.evals.harness.checks import CheckResult


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=600,
    )
    results.append(
        CheckResult("chess:pytest", tests.returncode == 0, (tests.stdout + tests.stderr)[-800:])
    )

    probe = root / "checks_probe.py"
    probe.write_text(
        "from chess_engine.board import parse_fen\n"
        "from chess_engine.movegen import legal_moves, perft\n"
        "start = parse_fen('rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1')\n"
        "kiwi = parse_fen('r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1')\n"
        "print(perft(start, 2), perft(kiwi, 1), len(legal_moves(start)))\n"
    )
    run = subprocess.run(
        [sys.executable, str(probe)], cwd=root, capture_output=True, text=True, timeout=300
    )
    results.append(
        CheckResult(
            "chess:probe",
            run.returncode == 0 and run.stdout.strip() == "400 48 20",
            (run.stdout + run.stderr)[-500:],
        )
    )
    return results
