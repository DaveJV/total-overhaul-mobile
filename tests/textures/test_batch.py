from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.textures.batch import (
    BatchError,
    BatchWorker,
    LayerLayout,
    OutputOverride,
    _safe_relative,
)
from total_overhaul_mobile.textures.strip import analyze_top_mip_strip, sha256_file

from dds_fixture import write_dds


def manifest_row(
    asset_id: str,
    relative_path: str,
    source_path: Path,
    *,
    layer_index: int = 0,
    effective: bool = True,
    container_id: str | None = None,
    member_path: str | None = None,
    shadowed_by: str | None = None,
) -> dict:
    size = source_path.stat().st_size if source_path.is_file() else 0
    return {
        "schema_version": "1.1",
        "asset_id": asset_id,
        "source_layer_id": f"layer-{layer_index}",
        "layer_index": layer_index,
        "source_path": str(source_path),
        "relative_path": relative_path,
        "container_id": container_id,
        "member_path": member_path,
        "lookup_key": relative_path.replace("\\", "/").lower(),
        "target_fold_key": relative_path.replace("\\", "/").lower(),
        "kind": "texture",
        "bytes": size,
        "sha256": None,
        "effective": effective,
        "shadowed_by": shadowed_by,
        "decision": "keep",
        "reason": "",
        "output_path": None,
        "output_bytes": None,
        "output_sha256": None,
    }


class BatchWorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data = self.root / "src" / "Data Files"
        self.mod_a = self.root / "src" / "modA"
        self.mod_b = self.root / "src" / "modB"
        self.nested = self.mod_a / "200 Addon"
        self.engine = self.root / "src" / "engine" / "resources" / "vfs"
        for directory in (self.data, self.mod_a, self.mod_b, self.nested, self.engine):
            directory.mkdir(parents=True, exist_ok=True)
        self.layout_path = self.root / "config-plan.json"
        self.layout_path.write_text(
            json.dumps(
                {
                    "target": {
                        "layout": {
                            "mappings": [
                                {"source_path": str(self.data), "target_relative": "Data Files"},
                                {"source_path": str(self.mod_a), "target_relative": "mod-0000"},
                                {"source_path": str(self.nested), "target_relative": "mod-0001"},
                                {"source_path": str(self.mod_b), "target_relative": "mod-0002"},
                            ],
                            "excluded": [{"source_path": str(self.engine)}],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        self.rows: list[dict] = []

        self.big = self.data / "textures" / "big.dds"
        write_dds(self.big, width=512, height=512, mipmaps=10, fourcc=b"DXT1")
        self.rows.append(manifest_row("diffuse", "textures/big.dds", self.big, layer_index=0))

        self.normal = self.mod_a / "Textures" / "rock_n.dds"
        write_dds(self.normal, width=512, height=512, mipmaps=10, fourcc=b"DXT5")
        self.rows.append(
            manifest_row(
                "normal-shadowed",
                "Textures/rock_n.dds",
                self.normal,
                layer_index=1,
                effective=False,
                shadowed_by="diffuse",
            )
        )

        self.dup_source = self.nested / "textures" / "a" / "dup.dds"
        write_dds(self.dup_source, width=256, height=256, mipmaps=9, fourcc=b"DXT1")
        self.rows.append(
            manifest_row(
                "dup-a",
                "200 Addon/textures/a/dup.dds",
                self.dup_source,
                layer_index=1,
            )
        )
        self.rows.append(
            manifest_row("dup-b", "textures/a/dup.dds", self.dup_source, layer_index=2)
        )

        self.icon = self.data / "Icons" / "item.dds"
        write_dds(self.icon, width=64, height=64, mipmaps=7, fourcc=b"DXT1")
        self.rows.append(manifest_row("icon", "Icons/item.dds", self.icon, layer_index=0))

        self.no_mip = self.mod_a / "textures" / "nomip_n.dds"
        write_dds(self.no_mip, width=512, height=512, mipmaps=1, fourcc=b"DXT1")
        self.rows.append(
            manifest_row("no-mip", "textures/nomip_n.dds", self.no_mip, layer_index=1)
        )

        self.wide = self.data / "textures" / "wide.dds"
        write_dds(self.wide, width=2048, height=8, mipmaps=1, fourcc=b"DXT1")
        self.rows.append(manifest_row("wide", "textures/wide.dds", self.wide, layer_index=0))

        self.png = self.data / "textures" / "sky.png"
        self.png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 64)
        self.rows.append(manifest_row("png", "textures/sky.png", self.png, layer_index=0))

        self.engine_tex = self.engine / "textures" / "omw.dds"
        write_dds(self.engine_tex, width=64, height=64, mipmaps=7, fourcc=b"DXT1")
        self.rows.append(
            manifest_row("engine", "textures/omw.dds", self.engine_tex, layer_index=9)
        )

        self.archive = manifest_row(
            "archive",
            "textures/inside.dds",
            self.data / "textures" / "inside.dds",
            container_id="bsa-id",
            member_path="textures/inside.dds",
        )
        self.rows.append(self.archive)

        self.atlas_source = self.mod_b / "textures" / "ATL" / "atlas_n.dds"
        write_dds(self.atlas_source, width=512, height=512, mipmaps=1, fourcc=b"DXT1")
        self.rows.append(
            manifest_row("atlas", "textures/ATL/atlas_n.dds", self.atlas_source, layer_index=3)
        )
        self.override_output = self.root / "private" / "atlas-out.dds"
        write_dds(self.override_output, width=128, height=128, mipmaps=1, fourcc=b"DXT1")
        self.override_path = self.root / "override.json"
        self.override_path.write_text(
            json.dumps(
                [
                    {
                        "asset_id": "atlas",
                        "source_sha256": sha256_file(self.atlas_source),
                        "output_path": str(self.override_output),
                        "output_sha256": sha256_file(self.override_output),
                        "transform": {
                            "method": "external_aspect_preserving_resize",
                            "tier": 128,
                            "encoder": {
                                "name": "texconv",
                                "version": "synthetic",
                                "sha256": "d" * 64,
                            },
                            "output_width": 128,
                            "output_height": 128,
                            "output_bytes": self.override_output.stat().st_size,
                            "format": "BC1",
                            "resampling": True,
                        },
                        "validation": {
                            "decoded_pixel_validation": {
                                "method": "independent_bc1_normal_map_compare",
                                "independent_of_encoder": True,
                                "source_decoded": True,
                                "output_decoded": True,
                                "samples": 64,
                                "ok": True,
                                "byte_identical": False,
                            }
                        },
                    }
                ]
            ),
            encoding="utf-8",
        )

        self.manifest = self.root / "manifest.jsonl"
        self.manifest.write_text(
            "\n".join(json.dumps(row) for row in self.rows) + "\n", encoding="utf-8"
        )
        self.staging = self.root / "private-staging"
        self.results = self.root / "results"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def worker(self, **kwargs) -> BatchWorker:
        overrides = kwargs.pop("overrides", OutputOverride.load(self.override_path))
        kwargs.setdefault("tier", 128)
        return BatchWorker(
            self.manifest,
            LayerLayout.from_plan(self.layout_path),
            self.staging,
            self.results,
            overrides=overrides,
            min_free_bytes=0,
            progress_every=1000,
            **kwargs,
        )

    def records(self) -> dict[str, dict]:
        path = self.results / "worker-manifest.jsonl"
        return {
            row["asset_id"]: row
            for row in (
                json.loads(line)
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
        }

    def test_full_staging_preserves_shadowed_layers_and_validates(self) -> None:
        summary = self.worker().run()
        records = self.records()

        self.assertEqual(summary["errors"]["count"], 0)
        self.assertEqual(summary["validation"]["failure_count"], 0)
        self.assertEqual(summary["coverage"]["loose_texture_rows"], len(self.rows) - 1)
        self.assertEqual(summary["coverage"]["archive_members_skipped"], 1)
        self.assertEqual(summary["coverage"]["engine_rows_skipped"], 1)

        self.assertEqual(records["diffuse"]["decision"], "transform_strip")
        self.assertEqual(records["diffuse"]["transform"]["output_width"], 128)
        self.assertEqual(records["normal-shadowed"]["decision"], "transform_strip")
        self.assertFalse(records["normal-shadowed"]["effective"])
        self.assertEqual(records["normal-shadowed"]["shadowed_by"], "diffuse")
        self.assertEqual(records["icon"]["decision"], "copy_protected")
        self.assertEqual(records["no-mip"]["decision"], "copy_exception")
        self.assertEqual(records["no-mip"]["reason"], "no_mipmaps")
        self.assertEqual(records["wide"]["decision"], "copy_exception")
        self.assertEqual(records["wide"]["reason"], "anomalous_aspect")
        self.assertEqual(records["png"]["decision"], "copy_non_dds")
        self.assertEqual(records["engine"]["decision"], "skip_engine")
        self.assertNotIn("archive", records)
        self.assertEqual(records["atlas"]["decision"], "transform_override")

        # The two rows share one physical source and are staged into two layers.
        self.assertEqual(records["dup-a"]["decision"], "transform_strip")
        self.assertEqual(records["dup-b"]["decision"], "transform_strip")
        self.assertEqual(records["dup-a"]["staging_path"], "mod-0000/200 Addon/textures/a/dup.dds")
        self.assertEqual(records["dup-b"]["staging_path"], "mod-0001/textures/a/dup.dds")
        deduplicated = [
            record
            for record in (records["dup-a"], records["dup-b"])
            if record.get("deduplicated_from")
        ]
        self.assertEqual(len(deduplicated), 1)
        self.assertIn(deduplicated[0]["deduplicated_from"], {"dup-a", "dup-b"})

        # Every transform is payload-preserving and every source is unchanged.
        for asset_id, record in records.items():
            if record["decision"] == "skip_engine":
                continue
            output = self.staging / Path(record["staging_path"])
            self.assertTrue(output.is_file(), asset_id)
            self.assertEqual(output.stat().st_size, record["output_bytes"])
            self.assertEqual(sha256_file(output), record["output_sha256"])
            self.assertTrue(record["validation"]["source_unchanged"], asset_id)
            if record["decision"] == "transform_strip":
                self.assertTrue(record["validation"]["payload_preserved"], asset_id)
                self.assertTrue(record["validation"]["header_matches_plan"], asset_id)

        self.assertEqual(
            summary["storage"]["staged_disk_bytes"],
            summary["storage"]["row_output_bytes"],
        )
        self.assertGreater(summary["storage"]["row_saved_bytes"], 0)
        self.assertTrue((self.results / "batch-summary.json").is_file())
        self.assertTrue((self.results / "batch-report.md").is_file())

    def test_resume_skips_complete_and_repairs_missing_or_changed_outputs(self) -> None:
        self.worker().run()
        first_records = self.records()

        second = self.worker().run()
        self.assertEqual(second["worker_manifest"]["appended_this_run"], 0)
        self.assertEqual(second["coverage"]["resumed_rows"], len(first_records))
        self.assertEqual(second["coverage"]["staged_rows"], len(first_records) - 1)

        missing = self.staging / Path(first_records["diffuse"]["staging_path"])
        missing.unlink()
        third = self.worker().run()
        self.assertEqual(third["worker_manifest"]["appended_this_run"], 1)
        self.assertTrue(missing.is_file())

        corrupt = self.staging / Path(first_records["normal-shadowed"]["staging_path"])
        blob = bytearray(corrupt.read_bytes())
        blob[-1] ^= 0xFF
        corrupt.write_bytes(blob)
        fourth = self.worker().run()
        self.assertEqual(fourth["worker_manifest"]["appended_this_run"], 1)
        self.assertEqual(sha256_file(corrupt), self.records()["normal-shadowed"]["output_sha256"])

        self.no_mip.write_bytes(self.no_mip.read_bytes() + b"\0" * 16)
        fifth = self.worker().run()
        # The changed source no longer matches the manifest bytes and is re-staged.
        self.assertEqual(fifth["worker_manifest"]["appended_this_run"], 1)
        record = self.records()["no-mip"]
        self.assertEqual(record["decision"], "copy_exception")
        self.assertEqual(record["reason"], "manifest_size_mismatch")
        self.assertFalse(record["manifest_size_matches"])

    def test_tier_change_invalidates_resume_records(self) -> None:
        first = self.worker().run()
        self.assertEqual(first["tier"], 128)
        records = self.records()
        first_params = next(iter(records.values()))["params_sha256"]
        self.assertTrue(first_params)

        second = self.worker(tier=256).run()
        self.assertEqual(second["tier"], 256)
        self.assertEqual(second["coverage"]["resumed_rows"], 0)
        self.assertEqual(
            second["worker_manifest"]["appended_this_run"], len(records)
        )
        self.assertTrue(
            all(
                record.get("params_sha256") != first_params
                for record in self.records().values()
            )
        )

    def test_override_identity_change_invalidates_resume_records(self) -> None:
        self.worker().run()
        document = json.loads(self.override_path.read_text(encoding="utf-8"))
        document[0]["transform"]["encoder"] = {
            "name": "texconv",
            "version": "stub",
            "sha256": "0" * 64,
        }
        self.override_path.write_text(json.dumps(document), encoding="utf-8")
        second = self.worker().run()
        self.assertEqual(second["coverage"]["resumed_rows"], 0)
        self.assertGreater(second["worker_manifest"]["appended_this_run"], 0)

    def test_missing_source_is_an_error_and_reported(self) -> None:
        missing_path = self.root / "src" / "modB" / "textures" / "missing.dds"
        row = manifest_row("missing", "textures/missing.dds", missing_path, layer_index=3)
        row["bytes"] = 100
        with self.manifest.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")
        summary = self.worker().run()
        self.assertEqual(summary["errors"]["count"], 1)
        self.assertEqual(summary["validation"]["failure_count"], 0)
        record = self.records()["missing"]
        self.assertEqual(record["decision"], "error")
        self.assertIn("source_stat_failed", record["error"])

    def test_layout_and_path_safety(self) -> None:
        layout = LayerLayout.from_plan(self.layout_path)
        assignment = layout.resolve(
            str(self.nested / "Icons" / "a" / "dup.dds"),
            "Icons/a/dup.dds",
            2,
        )
        self.assertEqual(assignment.target_layer, "mod-0001")
        engine = layout.resolve(
            str(self.engine / "textures" / "omw.dds"), "textures/omw.dds", 9
        )
        self.assertEqual(engine.kind, "engine")
        for bad in ("../escape.dds", "/absolute.dds", "C:/drive.dds", "a/../b.dds", ""):
            with self.assertRaises(BatchError):
                _safe_relative(bad)

    def test_override_hash_mismatch_fails_closed(self) -> None:
        override = json.loads(self.override_path.read_text(encoding="utf-8"))[0]
        override["source_sha256"] = "0" * 64
        self.override_path.write_text(json.dumps([override]), encoding="utf-8")
        summary = self.worker().run()
        self.assertEqual(summary["errors"]["count"], 1)
        record = self.records()["atlas"]
        self.assertEqual(record["decision"], "error")
        self.assertIn("override source hash", record["error"])


if __name__ == "__main__":
    unittest.main()
