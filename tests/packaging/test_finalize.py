from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.packaging.finalize import (
    AssemblyRefused,
    assemble_local,
    build_assembly_plan,
)
from total_overhaul_mobile.packaging.model import Blocker, PlanEntry, StagingPlan
from total_overhaul_mobile.packaging.texture_batch import load_batch


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_file(root: Path, relative: str, data: bytes) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def plan_entry(
    *,
    asset_id: str,
    relative: str,
    output: str,
    source: Path,
    kind: str,
    layer: str,
    data: bytes,
) -> PlanEntry:
    return PlanEntry(
        asset_ids=(asset_id,),
        role="loose",
        relative_path=relative,
        output_path=output,
        source_path=str(source),
        origin_source_path=str(source),
        kind=kind,
        bytes=len(data),
        sha256=digest(data),
        decision="keep",
        effective=True,
        layer_index=1,
        copy_mode="source-copy",
        layer_dir=layer,
        origin_bytes=len(data),
    )


def batch_row(
    *,
    asset_id: str,
    relative: str,
    source: Path,
    staging_path: str,
    target_layer: str,
    data: bytes,
) -> dict:
    return {
        "schema": "texture-batch-result-1",
        "asset_id": asset_id,
        "decision": "copy_exception",
        "relative_path": relative,
        "source_path": str(source),
        "source_layer_id": "layer",
        "layer_index": 1,
        "target_layer": target_layer,
        "layer_assignment": "layer",
        "staging_path": staging_path,
        "source_bytes": len(data),
        "output_bytes": len(data),
        "source_sha256": digest(data),
        "output_sha256": digest(data),
        "effective": True,
        "validation": {
            "source_unchanged": True,
            "byte_identical": True,
            "output_bytes_match": True,
            "header_matches_plan": True,
            "semantic_class_preserved": True,
            "alpha_capable_preserved": True,
        },
    }


class FinalizeTests(unittest.TestCase):
    def _setup(self, tmp: Path, *, staging_override: str | None = None):
        source_tex = write_file(tmp, "src/Textures/a.dds", b"T" * 20)
        source_mesh = write_file(tmp, "src/Meshes/b.nif", b"M" * 30)
        staging = tmp / "staging"
        staged = write_file(staging, "mod-0000/Textures/a.dds", b"T" * 20)
        texture_entry = plan_entry(
            asset_id="tex",
            relative="Textures/a.dds",
            output="mod-0000/Textures/a.dds",
            source=source_tex,
            kind="texture",
            layer="mod-0000",
            data=b"T" * 20,
        )
        mesh_entry = plan_entry(
            asset_id="mesh",
            relative="Meshes/b.nif",
            output="mod-0000/Meshes/b.nif",
            source=source_mesh,
            kind="mesh",
            layer="mod-0000",
            data=b"M" * 30,
        )
        plan = StagingPlan(
            generated_at="2026-12-05T00:00:00Z",
            device_serial="TEST",
            entries=[texture_entry, mesh_entry],
            layer_order=[
                {"target_relative": "Data Files", "kind": "game"},
                {"target_relative": "mod-0000", "kind": "mod"},
            ],
        )
        manifest = tmp / "manifest.jsonl"
        manifest.write_text(
            json.dumps(
                batch_row(
                    asset_id="tex",
                    relative="Textures/a.dds",
                    source=source_tex,
                    staging_path=staging_override
                    or "mod-0000/Textures/a.dds",
                    target_layer="mod-0000",
                    data=b"T" * 20,
                )
            )
            + "\n",
            encoding="utf-8",
        )
        batch = load_batch(manifest)
        summary = {
            "schema": "texture-batch-summary-1",
            "worker_manifest": {"sha256": batch.sha256, "records": 1},
            "coverage": {"staged_rows": 1},
            "storage": {"row_output_bytes": 20},
            "errors": {"count": 0},
            "validation": {"failure_count": 0},
        }
        extra_source = write_file(tmp, "src/Morrowind.ini", b"I" * 10)
        return plan, batch, summary, staging, extra_source, staged, source_tex, source_mesh

    def _build(self, tmp: Path, **kwargs):
        plan, batch, summary, staging, extra, *_ = self._setup(tmp, **kwargs)
        return build_assembly_plan(
            plan,
            batch,
            summary,
            staging_root=staging,
            extra_files=[("Morrowind.ini", extra)],
            budget_bytes=1_000_000,
            free_bytes=10_000_000,
            reserve_bytes=0,
        )

    def test_valid_plan_and_local_assembly(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            assembly = self._build(tmp)
            self.assertTrue(assembly.assembly_ready, assembly.blockers)
            self.assertEqual(len(assembly.files), 3)
            self.assertEqual(assembly.texture_files, 1)
            self.assertEqual(assembly.extra_files, 1)
            self.assertEqual(assembly.hardlink_bytes, 20)
            self.assertEqual(assembly.copy_bytes, 40)
            self.assertEqual(assembly.logical_bytes, 60)
            payload = tmp / "payload"
            results = tmp / "results"
            summary = assemble_local(
                assembly, payload, results, apply=True
            )
            self.assertTrue(summary["applied"])
            self.assertTrue(
                (payload / "mod-0000" / "Textures" / "a.dds").is_file()
            )
            self.assertTrue(
                (payload / "mod-0000" / "Meshes" / "b.nif").is_file()
            )
            self.assertTrue((payload / "Morrowind.ini").is_file())
            self.assertTrue((payload / "Data Files").is_dir())
            texture = payload / "mod-0000" / "Textures" / "a.dds"
            self.assertTrue(texture.samefile(tmp / "staging" / "mod-0000" / "Textures" / "a.dds"))
            self.assertEqual(
                (payload / "mod-0000" / "Meshes" / "b.nif").read_bytes(),
                b"M" * 30,
            )
            self.assertTrue((results / "final-manifest.jsonl").is_file())

    def test_resume_after_interruption(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            assembly = self._build(tmp)
            payload = tmp / "payload"
            results = tmp / "results"
            with self.assertRaises(AssemblyRefused):
                assemble_local(
                    assembly, payload, results, apply=True, fail_after=1
                )
            summary = assemble_local(assembly, payload, results, apply=True)
            self.assertTrue(summary["applied"])
            self.assertEqual(summary["files"], 3)

    def test_nonempty_payload_without_state_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            assembly = self._build(tmp)
            payload = tmp / "payload"
            payload.mkdir()
            (payload / "unexpected.txt").write_text("x", encoding="utf-8")
            with self.assertRaises(AssemblyRefused):
                assemble_local(assembly, payload, tmp / "results", apply=True)

    def test_resume_recopies_a_same_size_plan_item_with_new_content(self) -> None:
        import dataclasses

        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            assembly = self._build(tmp)
            payload = tmp / "payload"
            results = tmp / "results"
            assemble_local(assembly, payload, results, apply=True)
            target = payload / "mod-0000" / "Meshes" / "b.nif"
            self.assertEqual(target.read_bytes(), b"M" * 30)

            replacement = tmp / "replacement.nif"
            replacement.write_bytes(b"Z" * 30)
            changed = dataclasses.replace(
                next(
                    item
                    for item in assembly.files
                    if item.target_relative == "mod-0000/Meshes/b.nif"
                ),
                source_path=str(replacement),
                sha256=self._sha(replacement),
            )
            changed_assembly = dataclasses.replace(
                assembly,
                files=[
                    changed
                    if item.target_relative == "mod-0000/Meshes/b.nif"
                    else item
                    for item in assembly.files
                ],
            )
            summary = assemble_local(changed_assembly, payload, results, apply=True)
            self.assertEqual(target.read_bytes(), b"Z" * 30)
            self.assertGreaterEqual(summary["new_files_copied"], 1)

    def test_extra_payload_file_fails_assembly(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            assembly = self._build(tmp)
            payload = tmp / "payload"
            results = tmp / "results"
            assemble_local(assembly, payload, results, apply=True)
            (payload / "stale-extra.bin").write_bytes(b"x")
            with self.assertRaises(AssemblyRefused) as caught:
                assemble_local(assembly, payload, results, apply=True)
            self.assertIn("payload_listing_mismatch", str(caught.exception))

    @staticmethod
    def _sha(path: Path) -> str:
        import hashlib

        return hashlib.sha256(path.read_bytes()).hexdigest()

    def test_texture_path_mismatch_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            assembly = self._build(tmp, staging_override="mod-0000/Other/a.dds")
            self.assertFalse(assembly.assembly_ready)
            self.assertIn(
                "texture_path_mismatch",
                [item["code"] for item in assembly.blockers],
            )

    def test_structural_and_deployment_blockers_are_separated(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, batch, summary, staging, extra, *_ = self._setup(tmp)
            plan.blockers = [
                Blocker("target_collision", "synthetic collision"),
                Blocker("compatibility_unresolved", "device test pending"),
                Blocker("insufficient_free_space", "resolved by full batch"),
            ]
            assembly = build_assembly_plan(
                plan,
                batch,
                summary,
                staging_root=staging,
                extra_files=[("Morrowind.ini", extra)],
                budget_bytes=1_000_000,
                free_bytes=10_000_000,
                reserve_bytes=0,
            )
            self.assertIn(
                "target_collision", [item["code"] for item in assembly.blockers]
            )
            self.assertIn(
                "compatibility_unresolved",
                [item["code"] for item in assembly.deployment_blockers],
            )
            self.assertIn(
                "insufficient_free_space",
                [item["code"] for item in assembly.resolved_blockers],
            )
            self.assertNotIn(
                "insufficient_free_space",
                [item["code"] for item in assembly.blockers],
            )


if __name__ == "__main__":
    unittest.main()
