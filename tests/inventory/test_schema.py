from __future__ import annotations

import json
import unittest
from pathlib import Path

from total_overhaul_mobile.inventory.model import REQUIRED_FIELDS, SCHEMA_VERSION
from total_overhaul_mobile.inventory.model import AssetRow, SourceLayer, stable_id, validate_row

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "manifest-v1.1.schema.json"


class SchemaFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    def test_schema_is_loadable(self) -> None:
        self.assertEqual(self.schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertFalse(self.schema["additionalProperties"])

    def test_required_matches_model(self) -> None:
        self.assertEqual(set(self.schema["required"]), set(REQUIRED_FIELDS))
        self.assertEqual(set(self.schema["properties"]), set(REQUIRED_FIELDS))

    def test_schema_version(self) -> None:
        self.assertEqual(self.schema["properties"]["schema_version"]["const"], SCHEMA_VERSION)

    def test_decisions_enum_matches(self) -> None:
        self.assertEqual(
            set(self.schema["properties"]["decision"]["enum"]),
            {"keep", "transform", "omit", "unresolved"},
        )

    def test_kind_enum_is_closed(self) -> None:
        self.assertTrue(self.schema["properties"]["kind"]["enum"])

    def test_sample_row_satisfies_local_checks(self) -> None:
        layer = SourceLayer.create(2, "directory", "C:/mods/a")
        row = AssetRow(
            asset_id=stable_id("asset", layer.layer_id, "Textures/A.dds"),
            source_layer_id=layer.layer_id,
            layer_index=2,
            source_path="C:/mods/a/Textures/A.dds",
            relative_path="Textures/A.dds",
            container_id=None,
            member_path=None,
            lookup_key="textures/a.dds",
            target_fold_key="Textures/A.dds",
            kind="texture",
            bytes=1,
            effective=True,
            decision="keep",
            reason="test",
        ).to_json()
        self.assertEqual(validate_row(row), [])
        self.assertIn(row["kind"], self.schema["properties"]["kind"]["enum"])
        self.assertEqual(row["schema_version"], self.schema["properties"]["schema_version"]["const"])


if __name__ == "__main__":
    unittest.main()
