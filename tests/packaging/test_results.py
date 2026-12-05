from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.packaging.manifest import load_manifest
from total_overhaul_mobile.packaging.model import StagingPlan
from total_overhaul_mobile.packaging.results import apply_transform_results, load_transform_results

from pkg_fixtures import loose_row, sha256_bytes, write_file, write_manifest


def result_row(
    *,
    asset_id: str,
    source: Path,
    output: Path,
    source_bytes: int,
    output_bytes: int,
    source_sha: str,
    output_sha: str,
    valid: bool = True,
) -> dict:
    validation = {
        "payload_preserved": True,
        "source_unchanged": True,
        "output_size_matches_plan": True,
        "header_matches_plan": True,
        "semantic_class_preserved": True,
        "alpha_capable_preserved": True,
    }
    if not valid:
        validation["payload_preserved"] = False
    return {
        "schema": "texture-transform-result-1",
        "asset_id": asset_id,
        "relative_path": "Textures/a.dds",
        "source_path": str(source),
        "source_bytes": source_bytes,
        "source_sha256": source_sha,
        "output_path": str(output),
        "output_bytes": output_bytes,
        "output_sha256": output_sha,
        "decision": "transform",
        "validation": validation,
    }


class TransformResultTests(unittest.TestCase):
    def _setup(self, tmp: Path):
        source = write_file(tmp, "src/Textures/a.dds", b"O" * 20)
        output = write_file(tmp, "stage/a.dds", b"R" * 12)
        row = loose_row(
            relative_path="Textures/a.dds",
            source_path=source,
            size=20,
            kind="texture",
            sha256=sha256_bytes(b"O" * 20),
        )
        manifest = write_manifest(tmp / "manifest.jsonl", [row])
        dataset = load_manifest(manifest)
        results_path = tmp / "results.jsonl"
        results_path.write_text(
            json.dumps(
                result_row(
                    asset_id=row.asset_id,
                    source=source,
                    output=output,
                    source_bytes=20,
                    output_bytes=12,
                    source_sha=sha256_bytes(b"O" * 20),
                    output_sha=sha256_bytes(b"R" * 12),
                )
            )
            + "\n",
            encoding="utf-8",
        )
        return row, dataset, results_path, source, output

    def test_valid_result_is_applied_with_stage_root_containment(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            row, dataset, results_path, _, _ = self._setup(tmp)
            plan = StagingPlan(generated_at="now", device_serial="TEST")
            summary = apply_transform_results(
                dataset,
                load_transform_results(results_path),
                plan,
                transform_root=tmp / "stage",
            )
            self.assertEqual(plan.blockers, [])
            self.assertEqual(summary["accepted"], 1)
            self.assertEqual(dataset.by_asset_id[row.asset_id].decision, "transform")
            self.assertEqual(dataset.by_asset_id[row.asset_id].output_path, "a.dds")
            self.assertEqual(dataset.by_asset_id[row.asset_id].output_bytes, 12)

    def test_output_outside_stage_root_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            row, dataset, results_path, source, output = self._setup(tmp)
            plan = StagingPlan(generated_at="now", device_serial="TEST")
            summary = apply_transform_results(
                dataset,
                load_transform_results(results_path),
                plan,
                transform_root=tmp / "other-stage",
            )
            self.assertEqual(summary["accepted"], 0)
            self.assertIn(
                "transform_result_output_escape",
                [blocker.code for blocker in plan.blockers],
            )
            self.assertEqual(dataset.by_asset_id[row.asset_id].decision, "keep")

    def test_output_hash_mismatch_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            row, dataset, results_path, source, output = self._setup(tmp)
            payload = json.loads(results_path.read_text(encoding="utf-8"))
            payload["output_sha256"] = "0" * 64
            results_path.write_text(json.dumps(payload) + "\n", encoding="utf-8")
            plan = StagingPlan(generated_at="now", device_serial="TEST")
            summary = apply_transform_results(
                dataset,
                load_transform_results(results_path),
                plan,
                transform_root=tmp / "stage",
            )
            self.assertEqual(summary["accepted"], 0)
            self.assertIn(
                "transform_result_output_hash_mismatch",
                [blocker.code for blocker in plan.blockers],
            )

    def test_unknown_asset_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            row, dataset, results_path, source, output = self._setup(tmp)
            payload = json.loads(results_path.read_text(encoding="utf-8"))
            payload["asset_id"] = "unknown"
            results_path.write_text(json.dumps(payload) + "\n", encoding="utf-8")
            plan = StagingPlan(generated_at="now", device_serial="TEST")
            summary = apply_transform_results(
                dataset,
                load_transform_results(results_path),
                plan,
                transform_root=tmp / "stage",
            )
            self.assertEqual(summary["accepted"], 0)
            self.assertIn(
                "transform_result_unknown_asset",
                [blocker.code for blocker in plan.blockers],
            )

    def test_failed_validation_flag_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            row, dataset, results_path, source, output = self._setup(tmp)
            payload = json.loads(results_path.read_text(encoding="utf-8"))
            payload["validation"]["payload_preserved"] = False
            results_path.write_text(json.dumps(payload) + "\n", encoding="utf-8")
            plan = StagingPlan(generated_at="now", device_serial="TEST")
            summary = apply_transform_results(
                dataset,
                load_transform_results(results_path),
                plan,
                transform_root=tmp / "stage",
            )
            self.assertEqual(summary["accepted"], 0)
            self.assertIn(
                "transform_result_validation_failed",
                [blocker.code for blocker in plan.blockers],
            )

    def test_duplicate_result_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            row, dataset, results_path, source, output = self._setup(tmp)
            line = results_path.read_text(encoding="utf-8")
            results_path.write_text(line + line, encoding="utf-8")
            plan = StagingPlan(generated_at="now", device_serial="TEST")
            summary = apply_transform_results(
                dataset,
                load_transform_results(results_path),
                plan,
                transform_root=tmp / "stage",
            )
            self.assertEqual(summary["accepted"], 0)
            self.assertIn(
                "transform_result_invalid",
                [blocker.code for blocker in plan.blockers],
            )


if __name__ == "__main__":
    unittest.main()
