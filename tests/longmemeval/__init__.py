"""Standalone LongMemEval probe for the `context_agent` harness.

This package is deliberately independent of `tests/evals/`: it replays a
LongMemEval history through the real agent and measures how much the agent
remembers after repeated context-maintenance passes.
"""