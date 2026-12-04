"""Compaction keeps the newest unit, always."""

import unittest

from agentlab.compaction import fold_cut, message_units


class TestFoldCut(unittest.TestCase):
    """``fold_cut`` returns the first unit to keep; earlier units are folded."""

    @staticmethod
    def _units(sizes):
        units, index = [], 0
        for size in sizes:
            units.append((index, index + size))
            index += size
        return units

    @staticmethod
    def _cost(per_message):
        """A token counter for a synthetic history given per-message token counts."""
        return lambda index: per_message[index]

    def test_keeps_the_newest_unit_even_when_it_is_expensive(self):
        units = self._units([1, 1, 1, 1, 1])
        costs = [1000, 1000, 1000, 1000, 9000]
        cut = fold_cut(units, self._cost(costs), keep_budget=4000, system_tokens=0)
        self.assertEqual(cut, 4, "the newest unit must never be folded")
        self.assertLess(cut, len(units))

    def test_cheap_newest_unit_is_kept(self):
        units = self._units([1, 1, 1])
        costs = [5000, 5000, 100]
        self.assertEqual(fold_cut(units, self._cost(costs), keep_budget=4000), 2)

    def test_budget_floor_only_folds_what_it_must(self):
        # keep_budget=0 falls back to the 400-token floor. Both units cost 500,
        # so only the newest can be kept: the answer is 1, not 0 or 2.
        units = self._units([1, 1])
        self.assertEqual(fold_cut(units, self._cost([500, 500]), keep_budget=0), 1)

    def test_floor_is_not_an_unlimited_budget(self):
        # 200 tokens fit inside the 400-token floor, so nothing is folded.
        units = self._units([1, 1])
        self.assertEqual(fold_cut(units, self._cost([100, 100]), keep_budget=0), 0)

    def test_everything_folds_when_budget_allows(self):
        units = self._units([1, 1, 1])
        self.assertEqual(fold_cut(units, self._cost([10, 10, 10]), keep_budget=100000), 0)

    def test_multi_message_units_are_folded_whole(self):
        # unit 0 spans messages 0-2 (assistant + 2 results) and costs 5000 total;
        # unit 1 is a single 10-token user turn that must survive.
        units = [(0, 3), (3, 4)]
        costs = [2000, 1500, 1500, 10]
        self.assertEqual(fold_cut(units, self._cost(costs), keep_budget=100), 1)


class TestMessageUnits(unittest.TestCase):
    def test_assistant_turn_groups_with_its_results(self):
        def has_calls(index):
            return [2, 0, 0, 1][index]

        self.assertEqual(message_units(4, has_calls), [(0, 3), (3, 4)])

    def test_plain_messages_are_their_own_units(self):
        def has_calls(index):
            return 0

        self.assertEqual(message_units(3, has_calls), [(0, 1), (1, 2), (2, 3)])


if __name__ == "__main__":
    unittest.main()