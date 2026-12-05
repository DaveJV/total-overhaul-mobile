from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.packaging.hashing import sha256_file
from total_overhaul_mobile.packaging.texture_batch import load_batch, load_batch_summary


def base_row(asset_id: str, decision: str, *, staging: str | None, target: str | None):
    source_sha = "a" * 64
    row = {
        "schema": "texture-batch-result-1",
        "asset_id": asset_id,
        "decision": decision,
        "relative_path": "Textures/a.dds",
        "source_path": "C:/source/Textures/a.dds",
        "source_layer_id": "layer",
        "layer_index": 1,
        "target_layer": target,
        "layer_assignment": "engine" if decision == "skip_engine" else "layer",
        "staging_path": staging,
        "source_bytes": 100,
        "output_bytes": None if decision == "skip_engine" else 100,
        "source_sha256": None if decision == "skip_engine" else source_sha,
        "output_sha256": None if decision == "skip_engine" else source_sha,
        "effective": True,
        "validation": None if decision == "skip_engine" else {
            "source_unchanged": True,
            "byte_identical": True,
            "output_bytes_match": True,
            "header_matches_plan": True,
            "semantic_class_preserved": True,
            "alpha_capable_preserved": True,
        },
    }
    return row


def valid_override_transform() -> dict:
    return {
        "method": "external_aspect_preserving_resize",
        "resampling": True,
        "encoder": {
            "name": "texconv",
            "version": "stub",
            "sha256": "c" * 64,
        },
        "output_width": 10,
        "output_height": 20,
    }


def valid_decoded_pixel_validation() -> dict:
    return {
        "method": "independent_bc1_normal_map_compare",
        "decoder": "builtin_pure_python_bc1",
        "independent_of_encoder": True,
        "source_decoded": True,
        "output_decoded": True,
        "semantic_class": "normal",
        "samples": 4096,
        "grid": 64,
        "mean_angle_deg": 0.0,
        "p95_angle_deg": 0.0,
        "p99_angle_deg": 0.0,
        "max_angle_deg": 0.0,
        "normal_length_fraction": 1.0,
        "source_normal_length_fraction": 1.0,
        "p95_limit_deg": 12.0,
        "length_tolerance": 0.01,
        "ok": True,
        "byte_identical": False,
    }


def override_row() -> dict:
    row = base_row(
        "a", "transform_override", staging="mod-0000/a.dds", target="mod-0000"
    )
    row["output_bytes"] = 50
    row["transform"] = valid_override_transform()
    row["validation"].update(
        {
            "byte_identical": False,
            "output_size_matches_plan": True,
            "decoded_pixel_validation": valid_decoded_pixel_validation(),
        }
    )
    return row


class TextureBatchTests(unittest.TestCase):
    def _write(self, path: Path, rows: list[dict]) -> Path:
        path.write_text(
            "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8"
        )
        return path

    def test_copy_and_engine_rows_are_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.jsonl"
            self._write(
                path,
                [
                    base_row("a", "copy_exception", staging="mod-0000/a.dds", target="mod-0000"),
                    base_row("b", "skip_engine", staging=None, target=None),
                ],
            )
            batch = load_batch(path)
            self.assertEqual(batch.errors, [])
            self.assertEqual(len(batch.records), 2)
            self.assertEqual(batch.counts["copy_exception"], 1)
            self.assertEqual(batch.counts["skip_engine"], 1)
            self.assertEqual(batch.output_bytes, 100)
            self.assertEqual(batch.sha256, sha256_file(path))

    def test_copy_requires_byte_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.jsonl"
            row = base_row(
                "a", "copy_exception", staging="mod-0000/a.dds", target="mod-0000"
            )
            row["validation"]["byte_identical"] = False
            self._write(path, [row])
            batch = load_batch(path)
            self.assertTrue(any("byte_identical" in error for error in batch.errors))

    def test_transform_requires_payload_preservation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.jsonl"
            row = base_row(
                "a", "transform_strip", staging="mod-0000/a.dds", target="mod-0000"
            )
            row["output_bytes"] = 50
            row["validation"].update(
                {
                    "payload_preserved": True,
                    "output_size_matches_plan": True,
                    "header_matches_plan": True,
                    "source_sha256_before": "a" * 64,
                    "source_sha256_after": "a" * 64,
                    "output_sha256": "b" * 64,
                }
            )
            row["output_sha256"] = "b" * 64
            row["validation"].pop("byte_identical")
            self._write(path, [row])
            batch = load_batch(path)
            self.assertEqual(batch.errors, [])
            self.assertEqual(batch.counts["transform_strip"], 1)

    def test_override_requires_explicit_resample_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.jsonl"
            self._write(path, [override_row()])
            batch = load_batch(path)
            self.assertEqual(batch.errors, [])
            self.assertTrue(batch.records[0].is_override)

    def test_override_without_decoded_pixel_evidence_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.jsonl"
            row = override_row()
            row["validation"].pop("decoded_pixel_validation")
            self._write(path, [row])
            batch = load_batch(path)
            self.assertTrue(
                any("decoded pixel validation" in error for error in batch.errors),
                batch.errors,
            )

    def test_override_with_failing_metrics_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.jsonl"
            row = override_row()
            row["validation"]["decoded_pixel_validation"]["p95_angle_deg"] = 40.0
            row["validation"]["decoded_pixel_validation"]["ok"] = False
            self._write(path, [row])
            batch = load_batch(path)
            self.assertTrue(
                any("did not pass" in error for error in batch.errors), batch.errors
            )
            self.assertTrue(
                any("p95 angle" in error for error in batch.errors), batch.errors
            )

    def test_override_without_encoder_identity_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.jsonl"
            row = override_row()
            row["transform"].pop("encoder")
            self._write(path, [row])
            batch = load_batch(path)
            self.assertTrue(
                any("encoder identity" in error for error in batch.errors),
                batch.errors,
            )

    def test_override_does_not_require_or_invent_visual_review(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.jsonl"
            row = override_row()
            self.assertNotIn("visual_review", row["validation"])
            self._write(path, [row])
            batch = load_batch(path)
            self.assertEqual(batch.errors, [])

    def test_duplicate_staging_path_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.jsonl"
            self._write(
                path,
                [
                    base_row("a", "copy_exception", staging="mod-0000/a.dds", target="mod-0000"),
                    base_row("b", "copy_exception", staging="mod-0000/a.dds", target="mod-0000"),
                ],
            )
            batch = load_batch(path)
            self.assertTrue(any("duplicate staging_path" in error for error in batch.errors))

    def test_summary_loader(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "summary.json"
            path.write_text(json.dumps({"schema": "texture-batch-summary-1"}), encoding="utf-8")
            self.assertEqual(load_batch_summary(path)["schema"], "texture-batch-summary-1")


if __name__ == "__main__":
    unittest.main()
