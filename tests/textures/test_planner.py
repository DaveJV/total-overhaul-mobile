from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from textures.planner import build_plan, write_outputs
from textures.semantics import SemanticConfig

from dds_fixture import write_dds


def manifest_row(
    asset_id: str,
    relative_path: str,
    source_path: Path | str,
    size: int,
    *,
    container_id: str | None = None,
    member_path: str | None = None,
) -> dict:
    return {
        "schema_version": "1.1",
        "asset_id": asset_id,
        "source_layer_id": "layer",
        "layer_index": 0,
        "source_path": str(source_path),
        "relative_path": relative_path,
        "container_id": container_id,
        "member_path": member_path,
        "lookup_key": relative_path.replace("\\", "/").lower(),
        "target_fold_key": relative_path.replace("\\", "/").lower(),
        "kind": "texture",
        "bytes": size,
        "sha256": None,
        "effective": True,
        "shadowed_by": None,
        "decision": "keep",
        "reason": "effective winner for lookup key",
        "output_path": None,
        "output_bytes": None,
        "output_sha256": None,
    }


class PlannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.tex = self.root / "textures"
        self.rows: list[dict] = []

        specs = [
            ("diffuse", "textures/big_diffuse.dds", dict(width=2048, height=2048, mipmaps=12, fourcc=b"DXT1")),
            ("normal", "textures/rock_n.dds", dict(width=2048, height=2048, mipmaps=12, fourcc=b"DXT5")),
            ("icon", "Icons/a/ka_boots.dds", dict(width=64, height=64, mipmaps=7, fourcc=b"DXT1")),
            ("lookup", "textures/tx_lut.dds", dict(width=32, height=32, mipmaps=1, fourcc=b"DXT1")),
            (
                "volume",
                "Shaders/water_nrm.dds",
                dict(
                    width=8,
                    height=8,
                    mipmaps=3,
                    fourcc=b"",
                    bit_count=32,
                    rgb_masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000),
                    depth=4,
                    caps2=0x200000,
                ),
            ),
            ("bc7", "textures/bc7.dds", dict(width=256, height=256, mipmaps=1, dxgi_format=98)),
            ("wide", "textures/atlas_wide.dds", dict(width=16385, height=1, mipmaps=1, fourcc=b"DXT1")),
        ]
        for key, relative, kwargs in specs:
            path = self.root / relative.replace("\\", "/")
            write_dds(path, **kwargs)
            self.rows.append(manifest_row(key, relative, path, path.stat().st_size))

        self.missing_path = self.tex / "missing.dds"
        self.rows.append(manifest_row("missing", "textures/missing.dds", self.missing_path, 1000))

        png = self.tex / "sky.png"
        png.parent.mkdir(parents=True, exist_ok=True)
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 100)
        self.rows.append(manifest_row("png", "textures/sky.png", png, png.stat().st_size))

        self.rows.append(
            manifest_row(
                "archive-member",
                "textures/shared.dds",
                "Morrowind.bsa",
                500,
                container_id="container-id",
                member_path="textures/shared.dds",
            )
        )

        self.manifest = self.root / "manifest.jsonl"
        self.manifest.write_text(
            "\n".join(json.dumps(row) for row in self.rows) + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def row(self, result, relative: str):
        return next(row for row in result.rows if row.relative_path == relative)

    def test_projection_decisions_and_protection(self) -> None:
        result = build_plan(self.manifest, tiers=(1024, 2048))
        by_path = {row.relative_path: row for row in result.rows}

        diffuse = by_path["textures/big_diffuse.dds"]
        self.assertEqual(diffuse.semantic_class, "diffuse")
        self.assertFalse(diffuse.protected)
        self.assertEqual(diffuse.tiers[1024].decision, "propose_resize")
        self.assertEqual(diffuse.tiers[1024].width, 1024)
        self.assertEqual(diffuse.tiers[1024].projected_bytes, 699192)
        self.assertFalse(diffuse.tiers[1024].requires_validation)
        self.assertEqual(diffuse.tiers[2048].projected_bytes, diffuse.actual_bytes)

        normal = by_path["textures/rock_n.dds"]
        self.assertEqual(normal.semantic_class, "normal")
        self.assertEqual(normal.policy, "conditional")
        self.assertEqual(normal.tiers[1024].decision, "propose_resize")
        self.assertTrue(normal.tiers[1024].requires_validation)

        icon = by_path["Icons/a/ka_boots.dds"]
        self.assertEqual(icon.semantic_class, "ui")
        self.assertTrue(icon.protected)
        self.assertEqual(icon.tiers[1024].decision, "protected_keep")
        self.assertEqual(icon.tiers[1024].projected_bytes, icon.actual_bytes)

        lookup = by_path["textures/tx_lut.dds"]
        self.assertEqual(lookup.semantic_class, "lookup")
        self.assertTrue(lookup.protected)

        volume = by_path["Shaders/water_nrm.dds"]
        self.assertEqual(volume.semantic_class, "special")
        self.assertTrue(volume.protected)
        self.assertTrue(volume.volume)
        self.assertIn("volume_texture", volume.protect_reasons)

        bc7 = by_path["textures/bc7.dds"]
        self.assertEqual(bc7.semantic_class, "special")
        self.assertIn("unsupported_format:BC7_UNORM", bc7.protect_reasons)

        wide = by_path["textures/atlas_wide.dds"]
        self.assertTrue(wide.oversized)
        self.assertTrue(wide.exceeds_assumed_limit)
        self.assertTrue(wide.anomalous_aspect)

        missing = by_path["textures/missing.dds"]
        self.assertIsNotNone(missing.error)
        self.assertEqual(by_path["textures/sky.png"].protect_reasons, ["non_dds_texture"])
        self.assertEqual(by_path["textures/shared.dds"].protect_reasons, ["archive_member_whole_archive"])

    def test_coverage_totals_and_blockers(self) -> None:
        result = build_plan(self.manifest, tiers=(1024, 2048))
        coverage = result.summary["coverage"]
        self.assertEqual(coverage["effective_texture_rows"], 10)
        self.assertEqual(coverage["loose_dds_files"], 8)
        self.assertEqual(coverage["archive_texture_files"], 1)
        self.assertEqual(coverage["non_dds_files"], 1)

        codes = {blocker["code"] for blocker in result.blockers}
        self.assertIn("texture_parse_error", codes)
        self.assertIn("volume_texture", codes)
        self.assertIn("exceeds_assumed_device_max", codes)

        tier = result.summary["projections"]["1024"]
        self.assertEqual(tier["totals"]["files"], 7)
        class_total = sum(bucket["original_bytes"] for bucket in tier["by_class"].values())
        self.assertEqual(class_total, tier["totals"]["original_bytes"])
        self.assertGreaterEqual(
            tier["totals"]["conservative_projected_bytes"],
            tier["totals"]["projected_bytes"],
        )

        model = result.summary["size_model_check"]
        self.assertEqual(model["parsed_files"], 6)
        self.assertEqual(model["exact"], 6)
        self.assertEqual(model["actual_larger"], 0)
        self.assertEqual(model["actual_smaller"], 0)

        budget = result.summary["budget_context"]
        self.assertEqual(
            budget["inventory_effective_payload_bytes"],
            sum(row["bytes"] for row in self.rows),
        )
        self.assertEqual(budget["planning_target_min_bytes"], 40 * 1024**3)

    def test_configurable_suffix_changes_policy(self) -> None:
        config = SemanticConfig(normal_suffixes=("norm",))
        result = build_plan(self.manifest, tiers=(1024,), config=config)
        normal = self.row(result, "textures/rock_n.dds")
        self.assertEqual(normal.semantic_class, "diffuse")
        self.assertEqual(normal.policy, "project")
        self.assertFalse(normal.tiers[1024].requires_validation)

    def test_write_outputs_and_sample_staging(self) -> None:
        staging = self.root / "staging" / "sample"
        result = build_plan(
            self.manifest,
            tiers=(1024, 2048),
            sample_staging=staging,
            sample_max_files=4,
            sample_max_bytes=16 * 1024 * 1024,
        )
        self.assertIsNotNone(result.sample)
        self.assertGreaterEqual(result.sample["selected"], 2)
        self.assertTrue(result.sample["all_hash_match"])
        self.assertTrue(result.sample["all_metadata_match"])
        self.assertTrue(result.sample["all_sources_unchanged"])
        self.assertEqual(list(staging.iterdir()), [])

        written = write_outputs(result, self.root / "results")
        self.assertTrue(Path(written["plan"]).is_file())
        self.assertTrue(Path(written["summary"]).is_file())
        self.assertTrue(Path(written["report"]).is_file())
        lines = Path(written["plan"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), len(result.rows))
        report = Path(written["report"]).read_text(encoding="utf-8")
        self.assertIn("Tier projections by semantic class", report)
        self.assertIn("not certify", report)
        summary = json.loads(Path(written["summary"]).read_text(encoding="utf-8"))
        self.assertEqual(summary["coverage"]["loose_dds_files"], 8)


if __name__ == "__main__":
    unittest.main()
