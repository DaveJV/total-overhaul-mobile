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
            row = base_row(
                "a", "transform_override", staging="mod-0000/a.dds", target="mod-0000"
            )
            row["output_bytes"] = 50
            row["transform"] = {
                "method": "external_aspect_preserving_resize",
                "resampling": True,
                "output_width": 10,
                "output_height": 20,
            }
            row["validation"].update(
                {
                    "byte_identical": False,
                    "output_size_matches_plan": True,
                    "visual_review": "thumbnails",
                    "decoded_pixel_validation": "decoded",
                }
            )
            self._write(path, [row])
            batch = load_batch(path)
            self.assertEqual(batch.errors, [])
            self.assertTrue(batch.records[0].is_override)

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
