from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.packaging.projection import load_projection


class ProjectionTests(unittest.TestCase):
    def test_texture_tier_projection_is_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "plan.jsonl"
            path.write_text(
                json.dumps(
                    {
                        "asset_id": "a",
                        "actual_bytes": 100,
                        "tiers": {"1024": {"projected_bytes": 25}},
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            result = load_projection(path, tier="1024")
            self.assertEqual(result.errors, [])
            self.assertEqual(result.projected, {"a": 25})

    def test_direct_projected_bytes_is_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "plan.jsonl"
            path.write_text(
                json.dumps({"asset_id": "a", "actual_bytes": 100, "projected_bytes": 40})
                + "\n",
                encoding="utf-8",
            )
            result = load_projection(path)
            self.assertEqual(result.projected, {"a": 40})

    def test_projection_larger_than_actual_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "plan.jsonl"
            path.write_text(
                json.dumps({"asset_id": "a", "actual_bytes": 10, "projected_bytes": 11})
                + "\n",
                encoding="utf-8",
            )
            result = load_projection(path)
            self.assertEqual(result.projected, {})
            self.assertTrue(any("exceeds" in error for error in result.errors))

    def test_conflicting_projection_is_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "plan.jsonl"
            path.write_text(
                json.dumps({"asset_id": "a", "actual_bytes": 100, "projected_bytes": 40})
                + "\n"
                + json.dumps(
                    {"asset_id": "a", "actual_bytes": 100, "projected_bytes": 30}
                )
                + "\n",
                encoding="utf-8",
            )
            result = load_projection(path)
            self.assertTrue(any("conflicting" in error for error in result.errors))


if __name__ == "__main__":
    unittest.main()
