from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.inventory.model import (
    SCHEMA_VERSION,
    AssetRow,
    SourceLayer,
    stable_id,
    validate_row,
    write_jsonl,
)


def make_row(**overrides) -> dict:
    layer = SourceLayer.create(0, "directory", "C:/mods/a")
    row = AssetRow(
        asset_id=stable_id("asset", layer.layer_id, "A.dds"),
        source_layer_id=layer.layer_id,
        layer_index=0,
        source_path="C:/mods/a/A.dds",
        relative_path="A.dds",
        container_id=None,
        member_path=None,
        lookup_key="a.dds",
        target_fold_key="A.dds",
        kind="texture",
        bytes=10,
        effective=True,
        decision="keep",
        reason="test",
    ).to_json()
    row.update(overrides)
    return row


class ManifestTests(unittest.TestCase):
    def test_valid_row(self) -> None:
        self.assertEqual(validate_row(make_row()), [])

    def test_schema_version(self) -> None:
        self.assertEqual(make_row()["schema_version"], SCHEMA_VERSION)

    def test_missing_field_detected(self) -> None:
        row = make_row()
        del row["reason"]
        self.assertIn("missing fields", " ".join(validate_row(row)))

    def test_extra_field_detected(self) -> None:
        row = make_row(extra=True)
        self.assertIn("extra fields", " ".join(validate_row(row)))

    def test_ineffective_row_needs_winner(self) -> None:
        row = make_row(effective=False, shadowed_by=None)
        self.assertTrue(validate_row(row))

    def test_effective_row_must_not_have_winner(self) -> None:
        row = make_row(effective=True, shadowed_by="abc")
        self.assertTrue(validate_row(row))

    def test_member_requires_member_path(self) -> None:
        row = make_row(container_id="abc", member_path=None)
        self.assertTrue(validate_row(row))

    def test_unresolved_must_not_be_effective(self) -> None:
        row = make_row(decision="unresolved", effective=True)
        self.assertTrue(validate_row(row))

    def test_stable_id_is_delimiter_safe(self) -> None:
        self.assertNotEqual(stable_id("a\x1fb", "c"), stable_id("a", "b\x1fc"))
        self.assertEqual(stable_id("a", "b"), stable_id("a", "b"))

    def test_jsonl_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.jsonl"
            layer = SourceLayer.create(1, "archive", "C:/mods/v.bsa")
            rows = [
                AssetRow(
                    asset_id=stable_id("asset", layer.layer_id, "Textures/Ä.dds"),
                    source_layer_id=layer.layer_id,
                    layer_index=1,
                    source_path="C:/mods/v.bsa",
                    relative_path="Textures/Ä.dds",
                    container_id="container",
                    member_path="Textures/Ä.dds",
                    lookup_key="textures/Ä.dds",
                    target_fold_key="Textures/Ä.dds",
                    kind="texture",
                    bytes=5,
                    effective=False,
                    shadowed_by="other",
                    decision="keep",
                    reason="test",
                )
            ]
            count = write_jsonl(path, rows)
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(count, 1)
            parsed = json.loads(lines[0])
            self.assertEqual(parsed["relative_path"], "Textures/Ä.dds")
            self.assertEqual(validate_row(parsed), [])


if __name__ == "__main__":
    unittest.main()
