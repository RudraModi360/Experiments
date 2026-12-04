"""Prompt-budget arithmetic (the numbers in specs/chapter-11.md)."""

import unittest

from agentlab.context_budget import (
    CLEAR_TARGET_RATIO,
    KEEP_RATIO,
    SAFETY_MARGIN,
    TRIGGER_RATIO,
    Budget,
    needs_maintenance,
    thresholds,
    usable_prompt,
)

WINDOW, RESERVE, TOOLS = 32768, 8192, 2146


class TestUsablePrompt(unittest.TestCase):
    def test_reserves_headroom_and_tool_schemas(self):
        # (32768 - 8192) * 0.92 - 2146 == 20463
        self.assertEqual(usable_prompt(WINDOW, RESERVE, TOOLS), 20463)

    def test_small_window(self):
        self.assertEqual(usable_prompt(16384, 4096, TOOLS), 9158)

    def test_floor(self):
        self.assertEqual(usable_prompt(4096, 1024, 5000), 2000)

    def test_constants_match_chapter_11(self):
        self.assertEqual(SAFETY_MARGIN, 0.92)
        self.assertEqual(TRIGGER_RATIO, 0.75)
        self.assertEqual(CLEAR_TARGET_RATIO, 0.62)
        self.assertEqual(KEEP_RATIO, 0.35)


class TestThresholds(unittest.TestCase):
    def test_four_thresholds(self):
        self.assertEqual(thresholds(WINDOW, RESERVE, TOOLS), (20463, 15347, 12687, 7162))

    def test_budget_dataclass(self):
        budget = Budget.build(WINDOW, RESERVE, TOOLS)
        self.assertEqual((budget.usable, budget.trigger, budget.clear_target, budget.keep),
                         (20463, 15347, 12687, 7162))


class TestNeedsMaintenance(unittest.TestCase):
    def test_fires_above_trigger_only(self):
        budget = Budget.build(WINDOW, RESERVE, TOOLS)
        self.assertFalse(needs_maintenance(15347, budget))
        self.assertTrue(needs_maintenance(15348, budget))


if __name__ == "__main__":
    unittest.main()