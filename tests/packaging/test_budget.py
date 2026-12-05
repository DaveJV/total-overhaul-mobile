from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from packaging.budget import BudgetPolicy, evaluate_budget, staging_space_blockers

GIB = 1024**3


class BudgetTests(unittest.TestCase):
    def test_within_target_and_hard_cap(self) -> None:
        policy = BudgetPolicy(
            target_min_bytes=0,
            target_max_bytes=1000,
            reserve_bytes=100,
            measured_free_bytes=2000,
            measured_at="2026-12-05T00:00:00Z",
        )
        report = evaluate_budget(900, policy)
        self.assertTrue(report.within_target)
        self.assertTrue(report.within_hard_cap)
        self.assertEqual(report.headroom_bytes, 1000)
        self.assertEqual(report.blockers, [])

    def test_over_target_is_blocker(self) -> None:
        policy = BudgetPolicy(
            target_min_bytes=0,
            target_max_bytes=100,
            reserve_bytes=0,
            measured_free_bytes=1000,
            measured_at="2026-12-05T00:00:00Z",
        )
        report = evaluate_budget(101, policy)
        self.assertFalse(report.within_target)
        self.assertEqual(
            [item["code"] for item in report.blockers], ["budget_exceeds_target"]
        )

    def test_hard_cap_gate(self) -> None:
        policy = BudgetPolicy(
            target_min_bytes=0,
            target_max_bytes=10_000,
            reserve_bytes=100,
            measured_free_bytes=1000,
            measured_at="2026-12-05T00:00:00Z",
        )
        report = evaluate_budget(901, policy)
        self.assertFalse(report.within_hard_cap)
        self.assertIn("insufficient_free_space", [b["code"] for b in report.blockers])

    def test_missing_free_space_blocks(self) -> None:
        policy = BudgetPolicy(target_min_bytes=0, target_max_bytes=10_000)
        report = evaluate_budget(10, policy)
        self.assertIsNone(report.within_hard_cap)
        self.assertIn("free_space_unmeasured", [b["code"] for b in report.blockers])

    def test_missing_timestamp_blocks(self) -> None:
        policy = BudgetPolicy(
            target_min_bytes=0,
            target_max_bytes=10_000,
            reserve_bytes=0,
            measured_free_bytes=1000,
        )
        report = evaluate_budget(10, policy)
        self.assertIn(
            "free_space_timestamp_missing", [b["code"] for b in report.blockers]
        )

    def test_zero_plan_blocks(self) -> None:
        policy = BudgetPolicy(
            target_min_bytes=0,
            target_max_bytes=10_000,
            reserve_bytes=0,
            measured_free_bytes=1000,
            measured_at="2026-12-05T00:00:00Z",
        )
        report = evaluate_budget(0, policy)
        self.assertIn("empty_plan", [b["code"] for b in report.blockers])

    def test_default_target_is_40_to_50_gib(self) -> None:
        policy = BudgetPolicy()
        self.assertEqual(policy.target_min_bytes, 40 * GIB)
        self.assertEqual(policy.target_max_bytes, 50 * GIB)
        self.assertEqual(policy.reserve_bytes, 10 * GIB)

    def test_staging_space_gate(self) -> None:
        self.assertEqual(
            staging_space_blockers(100, free_bytes=200, reserve_bytes=100), []
        )
        self.assertEqual(
            [b["code"] for b in staging_space_blockers(101, free_bytes=200, reserve_bytes=100)],
            ["staging_space_insufficient"],
        )


if __name__ == "__main__":
    unittest.main()
