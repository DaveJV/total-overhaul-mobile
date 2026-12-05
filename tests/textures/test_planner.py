from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.textures.planner import build_plan, write_outputs
from total_overhaul_mobile.textures.semantics import SemanticConfig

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
            ("no-mip", "textures/no_mip.dds", dict(width=2048, height=2048, mipmaps=1, fourcc=b"DXT1")),
            (
                "mismatch",
                "textures/truncated.dds",
                dict(width=2048, height=2048, mipmaps=12, fourcc=b"DXT1", truncate_payload=100),
            ),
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
        result = build_plan(self.manifest, tiers=(1024,))
        by_path = {row.relative_path: row for row in result.rows}

        diffuse = by_path["textures/big_diffuse.dds"]
        self.assertEqual(diffuse.semantic_class, "diffuse")
        self.assertFalse(diffuse.protected)
        self.assertEqual(diffuse.tiers[1024].decision, "propose_strip")
        self.assertEqual(diffuse.tiers[1024].width, 1024)
        self.assertEqual(diffuse.tiers[1024].mipmaps, 11)
        self.assertEqual(diffuse.tiers[1024].dropped_levels, 1)
        self.assertEqual(diffuse.tiers[1024].projected_bytes, 699192)
        self.assertFalse(diffuse.tiers[1024].requires_validation)

        normal = by_path["textures/rock_n.dds"]
        self.assertEqual(normal.semantic_class, "normal")
        self.assertEqual(normal.policy, "conditional")
        self.assertEqual(normal.tiers[1024].decision, "propose_strip")
        self.assertTrue(normal.tiers[1024].requires_validation)
        self.assertEqual(normal.tiers[1024].projected_bytes, 1398256)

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
        self.assertEqual(wide.tiers[1024].decision, "noop_anomalous_aspect")

        no_mip = by_path["textures/no_mip.dds"]
        self.assertEqual(no_mip.tiers[1024].decision, "noop_no_mipmaps")
        self.assertEqual(no_mip.tiers[1024].projected_bytes, no_mip.actual_bytes)

        mismatch = by_path["textures/truncated.dds"]
        self.assertEqual(mismatch.tiers[1024].decision, "noop_geometry_mismatch")

        missing = by_path["textures/missing.dds"]
        self.assertIsNotNone(missing.error)
        self.assertEqual(by_path["textures/sky.png"].protect_reasons, ["non_dds_texture"])
        self.assertEqual(by_path["textures/shared.dds"].protect_reasons, ["archive_member_whole_archive"])

    def test_conservative_and_conditional_projections_keep_no_mip_exceptions(self) -> None:
        result = build_plan(self.manifest, tiers=(1024,))
        projection = result.summary["projections"]["1024"]
        conservative = projection["conservative"]["totals"]
        conditional = projection["conditional"]["totals"]

        self.assertEqual(conditional["proposed_files"], 2)
        self.assertEqual(conservative["proposed_files"], 1)
        big = self.row(result, "textures/big_diffuse.dds")
        normal = self.row(result, "textures/rock_n.dds")
        self.assertEqual(
            conservative["saved_bytes"],
            big.actual_bytes - big.tiers[1024].projected_bytes,
        )
        self.assertEqual(
            conditional["saved_bytes"],
            (big.actual_bytes - big.tiers[1024].projected_bytes)
            + (normal.actual_bytes - normal.tiers[1024].projected_bytes),
        )
        self.assertGreater(conditional["saved_bytes"], conservative["saved_bytes"])

        no_mip = self.row(result, "textures/no_mip.dds")
        self.assertEqual(no_mip.tiers[1024].projected_bytes, no_mip.actual_bytes)

        transform = result.summary["transform"]
        self.assertEqual(transform["method"], "drop_top_mips")
        self.assertFalse(transform["resampling"])
        self.assertEqual(transform["no_mip_over_tier"]["files"], 1)
        self.assertIn("no_mip_oversized", transform["exceptions"])

    def test_coverage_totals_and_blockers(self) -> None:
        result = build_plan(self.manifest, tiers=(1024,))
        coverage = result.summary["coverage"]
        self.assertEqual(coverage["effective_texture_rows"], 12)
        self.assertEqual(coverage["loose_dds_files"], 10)
        self.assertEqual(coverage["archive_texture_files"], 1)
        self.assertEqual(coverage["non_dds_files"], 1)

        codes = {blocker["code"] for blocker in result.blockers}
        for code in (
            "texture_parse_error",
            "volume_texture",
            "exceeds_assumed_device_max",
            "no_mip_oversized",
            "payload_geometry_mismatch",
            "anomalous_aspect_protected",
        ):
            self.assertIn(code, codes)

        tier = result.summary["projections"]["1024"]["conditional"]
        self.assertEqual(tier["totals"]["files"], 9)
        class_total = sum(bucket["original_bytes"] for bucket in tier["by_class"].values())
        self.assertEqual(class_total, tier["totals"]["original_bytes"])

        model = result.summary["size_model_check"]
        self.assertEqual(model["parsed_files"], 8)
        self.assertEqual(model["exact"], 7)
        self.assertEqual(model["actual_larger"] + model["actual_smaller"], 1)

        budget = result.summary["budget_context"]
        self.assertEqual(
            budget["inventory_effective_payload_bytes"],
            sum(row["bytes"] for row in self.rows),
        )
        self.assertEqual(budget["planning_target_min_bytes"], 40 * 1024**3)

    def test_manifest_size_mismatch_keeps_the_asset(self) -> None:
        source = self.root / "stale" / "stale.dds"
        write_dds(source, width=2048, height=2048, mipmaps=12, fourcc=b"DXT1")
        row = manifest_row("stale", "textures/stale.dds", source, source.stat().st_size - 1)
        manifest = self.root / "stale-manifest.jsonl"
        manifest.write_text(json.dumps(row) + "\n", encoding="utf-8")

        result = build_plan(manifest, tiers=(1024,))
        stale = result.rows[0]
        self.assertEqual(stale.tiers[1024].decision, "noop_not_eligible")
        self.assertEqual(stale.tiers[1024].reason, "manifest_size_mismatch")
        self.assertEqual(stale.tiers[1024].projected_bytes, stale.actual_bytes)
        self.assertIn(
            "manifest_size_mismatch",
            {blocker["code"] for blocker in result.blockers},
        )

    def test_configurable_suffix_changes_policy(self) -> None:
        config = SemanticConfig(normal_suffixes=("norm",))
        result = build_plan(self.manifest, tiers=(1024,), config=config)
        normal = self.row(result, "textures/rock_n.dds")
        self.assertEqual(normal.semantic_class, "diffuse")
        self.assertEqual(normal.policy, "project")
        self.assertFalse(normal.tiers[1024].requires_validation)

    def test_write_outputs_and_staging_transform_samples(self) -> None:
        staging = self.root / "private-staging" / "samples"
        result = build_plan(
            self.manifest,
            tiers=(1024,),
            sample_staging=staging,
            sample_max_files=4,
            sample_max_bytes=16 * 1024 * 1024,
            sample_max_file_bytes=8 * 1024 * 1024,
        )
        self.assertIsNotNone(result.sample)
        self.assertEqual(result.sample["emitted"], 2)
        self.assertTrue(result.sample["all_hash_match"])
        self.assertTrue(result.sample["all_metadata_match"])
        self.assertTrue(result.sample["all_sources_unchanged"])
        self.assertTrue(result.sample["all_size_match"])
        self.assertTrue(result.sample["all_semantics_preserved"])
        self.assertTrue(result.sample["all_alpha_preserved"])
        self.assertEqual(len(list(staging.iterdir())), 2)

        written = write_outputs(result, self.root / "results")
        self.assertTrue(Path(written["plan"]).is_file())
        self.assertTrue(Path(written["summary"]).is_file())
        self.assertTrue(Path(written["report"]).is_file())
        self.assertTrue(Path(written["transform_results"]).is_file())
        self.assertEqual(written["transform_samples"], 2)

        lines = Path(written["plan"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), len(result.rows))
        transform_lines = Path(written["transform_results"]).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(transform_lines), 2)
        first = json.loads(transform_lines[0])
        self.assertEqual(first["schema"], "texture-transform-result-1")
        self.assertTrue(first["validation"]["payload_preserved"])
        self.assertTrue(first["validation"]["source_unchanged"])
        self.assertTrue(first["output_sha256"])

        report = Path(written["report"]).read_text(encoding="utf-8")
        self.assertIn("Conditional view", report)
        self.assertIn("Conservative view", report)
        self.assertIn("No-mip and malformed exceptions", report)
        self.assertIn("not certify", report)
        summary = json.loads(Path(written["summary"]).read_text(encoding="utf-8"))
        self.assertEqual(summary["coverage"]["loose_dds_files"], 10)


if __name__ == "__main__":
    unittest.main()
