"""Shared pytest configuration for the eval suite.

The evals only run under ``deepeval test run`` (which sets ``DEEPEVAL=1``), so a
plain ``pytest`` run stays fast and never calls a model by accident.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Make the project .env (GEMINI_API_KEY, OLLAMA_HOST, ...) available to direct
# `deepeval test run` invocations too. Shell variables always win.
try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dotenv ships with deepeval
    pass
else:
    load_dotenv(REPO_ROOT / ".env", override=False)

# Fixture repos under cases/*/artifacts contain test files that are intentionally
# broken (they are the tasks). Never collect them as eval tests.
collect_ignore = [str(p) for p in (Path(__file__).parent / "cases").glob("*/artifacts")]

# Keep local runs offline: no Confident AI upload, no telemetry.
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "1")
os.environ.setdefault("CONFIDENT_API_KEY", "")

# Opt-in judge optimizations: keep one retry layer, not two. DeepEval rebuilds
# its settings singleton when the environment fingerprint changes, so setting
# this here also covers a direct `deepeval test run`.
if os.environ.get("EVAL_JUDGE_OPTIMIZE", "").strip().lower() in {"1", "true", "yes", "on"}:
    os.environ.setdefault("DEEPEVAL_RETRY_MAX_ATTEMPTS", "1")

# The system under test is the local uzu model by default. An explicit
# serving chain (EVAL_SERVING_CHAIN) turns the served SUT on automatically;
# otherwise opt in with EVAL_SERVING_DISABLE=0.
if os.environ.get("EVAL_SERVING_CHAIN", "").strip():
    os.environ.setdefault("EVAL_SERVING_DISABLE", "0")
else:
    os.environ.setdefault("EVAL_SERVING_DISABLE", "1")


@pytest.fixture(scope="session", autouse=True)
def _judge_preflight():
    """Check judge credentials once before the first eval case runs.

    Direct ``deepeval test run`` invocations bypass the ``evalctl`` CLI, so the
    same fail-fast check is applied here. It only runs for eval sessions.
    """
    if os.environ.get("DEEPEVAL") != "1":
        return
    from tests.evals.harness.judge import judge_preflight

    judge_preflight()


def pytest_collection_modifyitems(config, items):
    if os.environ.get("DEEPEVAL") == "1":
        return
    skip = pytest.mark.skip(
        reason="eval cases run under `deepeval test run` (DEEPEVAL=1), not plain pytest"
    )
    for item in items:
        item.add_marker(skip)
