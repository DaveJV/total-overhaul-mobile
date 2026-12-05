from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.packaging.budget import BudgetPolicy
from total_overhaul_mobile.packaging.gates import TargetFilesystem
from total_overhaul_mobile.packaging.manifest import load_manifest
from total_overhaul_mobile.packaging.omissions import AuthorizationBook
from total_overhaul_mobile.packaging.order import OrderSpec
from total_overhaul_mobile.packaging.plan import PlanRequest, build_plan
from total_overhaul_mobile.packaging.shadows import project_shadow_omissions

from pkg_fixtures import (
    complete_authorization,
    container_row,
    default_mappings,
    loose_row,
    write_authorizations,
    write_compat,
    write_config_plan,
    write_file,
    write_manifest,
    write_order,
    write_target_fs,
)

SERIAL = "TEST-SERIAL"


def policy() -> BudgetPolicy:
    return BudgetPolicy(
        target_min_bytes=0,
        target_max_bytes=100_000,
        reserve_bytes=0,
        measured_free_bytes=10_000,
        measured_at="2026-12-05T00:00:00Z",
    )


class ProjectionTests(unittest.TestCase):
    def _dataset(self, tmp: Path, rows):
        manifest = write_manifest(tmp / "manifest.jsonl", rows)
        return load_manifest(manifest)

    def test_eligible_shadow_is_conditional_and_never_applied(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            winner = loose_row(
                relative_path="Textures/x.dds",
                source_path=write_file(tmp, "layer2/Textures/x.dds", b"w" * 10),
                size=10,
                layer_index=2,
                kind="texture",
                effective=True,
            )
            loser = loose_row(
                relative_path="Textures/x.dds",
                source_path=write_file(tmp, "layer1/Textures/x.dds", b"o" * 6),
                size=6,
                layer_index=1,
                kind="texture",
                effective=False,
                shadowed_by=winner.asset_id,
            )
            dataset = self._dataset(tmp, [winner, loser])
            projection = project_shadow_omissions(
                dataset,
                required_asset_ids=set(),
                retained_asset_ids={winner.asset_id, loser.asset_id},
                target_filesystem_mode="case_sensitive",
            )
            self.assertEqual(len(projection.candidates), 1)
            candidate = projection.candidates[0]
            self.assertTrue(candidate.conditional)
            self.assertFalse(candidate.eligible)
            self.assertIn("engine_lookup_equivalence_proven", candidate.required_proofs)
            self.assertIn("explicit_path_access_ruled_out", candidate.required_proofs)
            self.assertFalse(candidate.to_json()["omission_applied"])

    def test_plugin_shadow_and_archive_member_are_withheld(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            winner = loose_row(
                relative_path="Textures/x.dds",
                source_path=write_file(tmp, "a/Textures/x.dds", b"w" * 10),
                size=10,
                kind="texture",
                effective=True,
            )
            plugin = loose_row(
                relative_path="Example.esp",
                source_path=write_file(tmp, "a/Example.esp", b"p" * 10),
                size=10,
                kind="plugin",
                effective=False,
                shadowed_by=winner.asset_id,
            )
            plugin.relative_path = "Example.esp"
            dataset = self._dataset(tmp, [winner, plugin])
            projection = project_shadow_omissions(
                dataset,
                required_asset_ids=set(),
                retained_asset_ids={winner.asset_id, plugin.asset_id},
                target_filesystem_mode="case_sensitive",
            )
            self.assertEqual(projection.candidates, [])
            reasons = projection.withheld[0].disqualifiers
            self.assertIn("plugin_asset", reasons)

    def test_required_content_is_not_a_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            winner = loose_row(
                relative_path="Textures/x.dds",
                source_path=write_file(tmp, "a/Textures/x.dds", b"w" * 10),
                size=10,
                kind="texture",
                effective=True,
            )
            loser = loose_row(
                relative_path="Textures/y.dds",
                source_path=write_file(tmp, "a/Textures/y.dds", b"o" * 6),
                size=6,
                kind="texture",
                effective=False,
                shadowed_by=winner.asset_id,
            )
            dataset = self._dataset(tmp, [winner, loser])
            projection = project_shadow_omissions(
                dataset,
                required_asset_ids={loser.asset_id},
                retained_asset_ids={winner.asset_id, loser.asset_id},
                target_filesystem_mode="case_sensitive",
            )
            self.assertEqual(projection.candidates, [])
            self.assertIn(
                "required_content_or_groundcover",
                projection.withheld[0].disqualifiers,
            )

    def test_winner_not_retained_is_withheld(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            winner = loose_row(
                relative_path="Textures/x.dds",
                source_path=write_file(tmp, "a/Textures/x.dds", b"w" * 10),
                size=10,
                kind="texture",
                effective=True,
            )
            loser = loose_row(
                relative_path="Textures/x.dds",
                source_path=write_file(tmp, "b/Textures/x.dds", b"o" * 6),
                size=6,
                layer_index=2,
                kind="texture",
                effective=False,
                shadowed_by=winner.asset_id,
            )
            dataset = self._dataset(tmp, [winner, loser])
            projection = project_shadow_omissions(
                dataset,
                required_asset_ids=set(),
                retained_asset_ids={loser.asset_id},
                target_filesystem_mode="case_sensitive",
            )
            self.assertIn("winner_not_retained", projection.withheld[0].disqualifiers)

    def test_within_layer_duplicate_is_withheld(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            winner = loose_row(
                relative_path="Textures/x.dds",
                source_path=write_file(tmp, "a/Textures/x.dds", b"w" * 10),
                size=10,
                layer_index=0,
                kind="texture",
                effective=True,
            )
            loser = loose_row(
                relative_path="Textures/x.dds",
                source_path=write_file(tmp, "b/Textures/x.dds", b"o" * 6),
                size=6,
                layer_index=1,
                kind="texture",
                effective=False,
                shadowed_by=winner.asset_id,
            )
            duplicate = loose_row(
                relative_path="Textures/X.dds",
                source_path=write_file(tmp, "b/Textures/X.dds", b"d" * 4),
                size=4,
                layer_index=1,
                kind="texture",
                effective=False,
                shadowed_by=winner.asset_id,
            )
            dataset = self._dataset(tmp, [winner, loser, duplicate])
            projection = project_shadow_omissions(
                dataset,
                required_asset_ids=set(),
                retained_asset_ids={
                    winner.asset_id,
                    loser.asset_id,
                    duplicate.asset_id,
                },
                target_filesystem_mode="case_sensitive",
            )
            labels = {
                item.asset_id: item.disqualifiers for item in projection.withheld
            }
            self.assertIn("within_layer_duplicate", labels[loser.asset_id])


class PlanIntegrationTests(unittest.TestCase):
    def test_plan_retains_shadowed_rows_and_reports_projection(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            base = tmp / "base"
            mod = tmp / "mod"
            bsa = write_file(base, "Morrowind.bsa", b"M" * 100)
            esm = write_file(base, "Morrowind.esm", b"e" * 50)
            winner = loose_row(
                relative_path="Textures/x.dds",
                source_path=write_file(mod, "Textures/x.dds", b"w" * 10),
                size=10,
                layer_index=1,
                kind="texture",
                effective=True,
            )
            loser = loose_row(
                relative_path="Textures/x.dds",
                source_path=write_file(base, "Textures/x.dds", b"o" * 6),
                size=6,
                layer_index=0,
                kind="texture",
                effective=False,
                shadowed_by=winner.asset_id,
            )
            container = container_row(
                relative_path="Morrowind.bsa", source_path=bsa, size=100
            )
            content = loose_row(
                relative_path="Morrowind.esm",
                source_path=esm,
                size=50,
                kind="plugin",
            )
            manifest = write_manifest(
                tmp / "manifest.jsonl", [container, content, winner, loser]
            )
            order = write_order(
                tmp / "order.json",
                data_dirs=[str(base), str(mod)],
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
            )
            layout = write_config_plan(
                tmp / "config-plan.json",
                mappings=default_mappings([base, mod]),
            )
            target = TargetFilesystem.load(
                write_target_fs(tmp / "target-fs.json", serial=SERIAL)
            )
            compat = write_compat(
                tmp / "compat.json", names=["Morrowind.esm"]
            )
            from total_overhaul_mobile.packaging.gates import CompatibilityClearance

            request = PlanRequest(
                manifest_path=manifest,
                order_path=order,
                device_serial=SERIAL,
                layout_path=layout,
                policy=policy(),
                target_filesystem=target,
                compatibility=CompatibilityClearance.load(compat),
                authorizations=AuthorizationBook.empty(),
                generated_at="2026-12-05T00:00:00Z",
            )
            plan = build_plan(request)
            paths = {entry.target_path for entry in plan.entries}
            self.assertIn("Data Files/Textures/x.dds", paths)
            self.assertIn("mod-0000/Textures/x.dds", paths)
            self.assertEqual(plan.required_bytes, 100 + 50 + 10 + 6)
            self.assertNotIn(
                "shadow_omission_conditional_only",
                [b.code for b in plan.blockers],
            )
            self.assertTrue(
                any("shadowed asset" in warning for warning in plan.warnings)
            )
            self.assertEqual(plan.omissions, [])
            self.assertFalse(plan.deployable)


if __name__ == "__main__":
    unittest.main()
