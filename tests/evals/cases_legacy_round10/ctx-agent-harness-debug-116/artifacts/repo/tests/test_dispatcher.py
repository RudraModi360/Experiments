"""Tool-call/result pairing."""

import unittest

from agentlab.dispatcher import pair_results, unpaired_calls


class TestPairResults(unittest.TestCase):
    def setUp(self):
        # ids are a monotonically increasing counter, but the calls COMPLETE out
        # of order: c2 answers first (101), then c4 (102), then c1, then c3.
        self.calls = [{"id": "c1"}, {"id": "c2"}, {"id": "c3"}, {"id": "c4"}]
        self.results = [
            {"id": 101, "tool_call_id": "c2"},
            {"id": 102, "tool_call_id": "c4"},
            {"id": 103, "tool_call_id": "c1"},
            {"id": 104, "tool_call_id": "c3"},
        ]

    def test_pairs_on_tool_call_id_not_id_order(self):
        paired = pair_results(self.calls, self.results)
        self.assertEqual(paired, {"c1": "103", "c2": "101", "c3": "104", "c4": "102"})

    def test_in_order_completion_is_not_required(self):
        results = [{"id": 201, "tool_call_id": "c1"}, {"id": 202, "tool_call_id": "c2"}]
        self.assertEqual(pair_results(self.calls[:2], results), {"c1": "201", "c2": "202"})

    def test_result_ids_may_be_arbitrary_strings(self):
        results = [
            {"id": "zz-9", "tool_call_id": "c2"},
            {"id": "aa-1", "tool_call_id": "c4"},
            {"id": "mm-5", "tool_call_id": "c1"},
        ]
        paired = pair_results(self.calls, results)
        self.assertEqual(paired["c1"], "mm-5")
        self.assertEqual(paired["c2"], "zz-9")
        self.assertEqual(paired["c4"], "aa-1")

    def test_calls_without_results_are_none(self):
        # results[:2] answers c2 and c4 (in that completion order).
        paired = pair_results(self.calls, self.results[:2])
        self.assertIsNone(paired["c1"])
        self.assertIsNone(paired["c3"])
        self.assertEqual(unpaired_calls(self.calls, self.results[:2]), ["c1", "c3"])

    def test_empty_inputs(self):
        self.assertEqual(pair_results([], []), {})
        self.assertEqual(unpaired_calls([], []), [])


if __name__ == "__main__":
    unittest.main()