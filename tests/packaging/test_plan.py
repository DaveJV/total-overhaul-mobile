from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.packaging.budget import BudgetPolicy
from total_overhaul_mobile.packaging.gates import CompatibilityClearance, TargetFilesystem
from total_overhaul_mobile.packaging.manifest import load_manifest
from total_overhaul_mobile.packaging.model import StagingPlan
from total_overhaul_mobile.packaging.omissions import AuthorizationBook
from total_overhaul_mobile.packaging.plan import PlanRequest, build_plan

from pkg_fixtures import (
    TARGET_ROOT,
    complete_authorization,
    container_row,
    default_mappings,
    loose_row,
    member_row,
    sha256_bytes,
    write_authorizations,
    write_compat,
    write_config_plan,
    write_file,
    write_manifest,
    write_order,
    write_target_fs,
)

SERIAL = "TEST-SERIAL"


def small_policy(
    *,
    free: int = 100_000,
    target_max: int = 100_000,
    target_min: int = 0,
    reserve: int = 0,
    measured_at: str = "2026-12-05T00:00:00Z",
) -> BudgetPolicy:
    return BudgetPolicy(
        target_min_bytes=target_min,
        target_max_bytes=target_max,
        reserve_bytes=reserve,
        measured_free_bytes=free,
        measured_at=measured_at,
    )


def base_sources(root: Path) -> tuple[Path, Path, Path]:
    bsa = write_file(root, "src/Morrowind.bsa", b"M" * 100)
    esm = write_file(root, "src/Morrowind.esm", b"e" * 50)
    texture = write_file(root, "src/a.dds", b"t" * 30)
    return bsa, esm, texture


def base_rows(bsa: Path, esm: Path, texture: Path):
    container = container_row(relative_path="Morrowind.bsa", source_path=bsa, size=100)
    content = loose_row(
        relative_path="Morrowind.esm",
        source_path=esm,
        size=50,
        kind="plugin",
    )
    asset = loose_row(
        relative_path="Textures/a.dds",
        source_path=texture,
        size=30,
        kind="texture",
    )
    return container, content, asset


def make_request(
    tmp: Path,
    rows,
    *,
    archives=("Morrowind.bsa",),
    content=("Morrowind.esm",),
    groundcover=(),
    target_mode: str | None = "case_sensitive",
    target_serial: str = SERIAL,
    compatibility: bool = True,
    compat_names: list[str] | None = None,
    compat_status: str = "verified",
    auth_items: list[dict] | None = None,
    policy: BudgetPolicy | None = None,
    transform_root: Path | None = None,
    verify_hashes: str = "manifest",
    serial: str = SERIAL,
    allow_absolute: bool = False,
    data_dirs: list[Path | str] | None = None,
    layout_mappings: list[dict] | None = None,
    excluded: list[dict] | None = None,
    engine_vfs_dir: str = "",
) -> PlanRequest:
    manifest = write_manifest(tmp / "manifest.jsonl", rows)
    sources = [str(item) for item in (data_dirs or [tmp / "src"])]
    order = write_order(
        tmp / "order.json",
        data_dirs=sources,
        fallback_archives=list(archives),
        content=list(content),
        groundcover=list(groundcover),
    )
    mappings = layout_mappings or default_mappings(sources)
    layout = write_config_plan(
        tmp / "config-plan.json",
        mappings=mappings,
        excluded=excluded,
        engine_vfs_dir=engine_vfs_dir,
    )
    if target_mode is None:
        target = TargetFilesystem.unknown()
    else:
        target = TargetFilesystem.load(
            write_target_fs(
                tmp / "target-fs.json", mode=target_mode, serial=target_serial
            )
        )
    if compatibility:
        names = (
            compat_names
            if compat_names is not None
            else list(content) + list(groundcover)
        )
        clearance = CompatibilityClearance.load(
            write_compat(tmp / "compat.json", names=names, status=compat_status)
        )
    else:
        clearance = None
    if auth_items:
        authorizations = AuthorizationBook.load(
            write_authorizations(tmp / "auth.json", auth_items)
        )
    else:
        authorizations = AuthorizationBook.empty()
    return PlanRequest(
        manifest_path=manifest,
        order_path=order,
        device_serial=serial,
        layout_path=layout,
        policy=policy or small_policy(),
        target_filesystem=target,
        compatibility=clearance,
        authorizations=authorizations,
        transform_root=transform_root,
        allow_absolute_transform_outputs=allow_absolute,
        verify_hashes=verify_hashes,
        generated_at="2026-12-05T00:00:00Z",
    )


def codes(plan: StagingPlan) -> list[str]:
    return [blocker.code for blocker in plan.blockers]


class BasePlanTests(unittest.TestCase):
    def test_valid_synthetic_plan_has_no_blockers_but_no_deployment(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(make_request(tmp, rows))
            self.assertEqual(codes(plan), [])
            self.assertTrue(plan.deployable)
            self.assertFalse(plan.deployment_enabled)
            self.assertFalse(plan.to_json()["deployment_enabled"])
            self.assertEqual(plan.gate_status, "not_certified")
            self.assertEqual(plan.required_bytes, 180)
            self.assertEqual(
                [item["name"] for item in plan.content_order], ["Morrowind.esm"]
            )
            self.assertEqual(
                [item["name"] for item in plan.archive_order], ["Morrowind.bsa"]
            )
            self.assertEqual(
                {entry.target_path for entry in plan.entries},
                {
                    "Data Files/Morrowind.bsa",
                    "Data Files/Morrowind.esm",
                    "Data Files/Textures/a.dds",
                },
            )
            self.assertEqual(plan.target_root, TARGET_ROOT)
            self.assertTrue(all(entry.layer_dir == "Data Files" for entry in plan.entries))

    def test_whole_archive_is_one_container_copy(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(make_request(tmp, rows))
            containers = [entry for entry in plan.entries if entry.role == "container"]
            self.assertEqual(len(containers), 1)
            self.assertEqual(containers[0].copy_mode, "container-copy")
            self.assertEqual(containers[0].bytes, 100)

    def test_shadowed_rows_are_retained(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            winner = loose_row(
                relative_path="Textures/a.dds",
                source_path=texture,
                size=30,
                layer_index=2,
                kind="texture",
                effective=True,
            )
            shadow = loose_row(
                relative_path="Textures/A.dds",
                source_path=write_file(tmp, "src/shadow.dds", b"s" * 10),
                size=10,
                layer_index=1,
                kind="texture",
                effective=False,
                shadowed_by=winner.asset_id,
            )
            container, content, _ = base_rows(bsa, esm, write_file(tmp, "unused", b""))
            plan = build_plan(make_request(tmp, [container, content, winner, shadow]))
            self.assertEqual(codes(plan), [])
            paths = {entry.target_path for entry in plan.entries}
            self.assertIn("Data Files/Textures/A.dds", paths)
            self.assertIn("Data Files/Textures/a.dds", paths)
            self.assertTrue(
                any("shadowed rows are retained" in warning for warning in plan.warnings)
            )

    def test_identical_physical_source_at_one_path_is_copied_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            duplicate = loose_row(
                relative_path="Textures/a.dds",
                source_path=texture,
                size=30,
                layer_index=3,
                kind="texture",
                effective=False,
                shadowed_by=asset.asset_id,
            )
            plan = build_plan(make_request(tmp, [container, content, asset, duplicate]))
            self.assertEqual(codes(plan), [])
            matches = [e for e in plan.entries if e.target_path == "Data Files/Textures/a.dds"]
            self.assertEqual(len(matches), 1)
            self.assertEqual(len(matches[0].asset_ids), 2)
            self.assertEqual(plan.required_bytes, 180)
            self.assertTrue(
                any("coalesced" in warning for warning in plan.warnings)
            )


class OmissionTests(unittest.TestCase):
    def test_omission_without_authorization_is_blocked_and_retained(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            optional = loose_row(
                relative_path="Sound/optional.wav",
                source_path=write_file(tmp, "src/optional.wav", b"o" * 20),
                size=20,
                kind="sound",
                effective=False,
                shadowed_by=content.asset_id,
                decision="omit",
            )
            plan = build_plan(make_request(tmp, [container, content, asset, optional]))
            self.assertIn("omission_not_authorized_pending_device_proof", codes(plan))
            self.assertIn(
                "Data Files/Sound/optional.wav",
                {entry.target_path for entry in plan.entries},
            )
            self.assertEqual(plan.omissions, [])
            self.assertEqual(len(plan.omission_requests), 1)
            self.assertFalse(plan.omission_requests[0]["applied"])

    def test_omission_with_complete_authorization_is_still_deferred(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            optional = loose_row(
                relative_path="Sound/optional.wav",
                source_path=write_file(tmp, "src/optional.wav", b"o" * 20),
                size=20,
                kind="sound",
                effective=False,
                shadowed_by=content.asset_id,
                decision="omit",
            )
            plan = build_plan(
                make_request(
                    tmp,
                    [container, content, asset, optional],
                    auth_items=[complete_authorization(optional.asset_id)],
                )
            )
            self.assertIn("omission_not_authorized_pending_device_proof", codes(plan))
            self.assertIn(
                "Data Files/Sound/optional.wav",
                {entry.target_path for entry in plan.entries},
            )
            self.assertEqual(plan.omissions, [])
            self.assertTrue(plan.omission_requests[0]["authorization_complete"])
            self.assertFalse(plan.omission_requests[0]["applied"])
            self.assertEqual(plan.required_bytes, 200)

    def test_omission_with_incomplete_evidence_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            optional = loose_row(
                relative_path="Sound/optional.wav",
                source_path=write_file(tmp, "src/optional.wav", b"o" * 20),
                size=20,
                kind="sound",
                effective=False,
                shadowed_by=content.asset_id,
                decision="omit",
            )
            item = complete_authorization(optional.asset_id)
            item["evidence"]["target_filesystem_proven"] = False
            plan = build_plan(
                make_request(tmp, [container, content, asset, optional], auth_items=[item])
            )
            self.assertIn("omission_not_authorized_pending_device_proof", codes(plan))
            self.assertIn(
                "Data Files/Sound/optional.wav",
                {entry.target_path for entry in plan.entries},
            )
            self.assertFalse(plan.omission_requests[0]["authorization_complete"])

    def test_effective_winner_cannot_be_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, _ = base_rows(bsa, esm, texture)
            winner = loose_row(
                relative_path="Textures/win.dds",
                source_path=write_file(tmp, "src/win.dds", b"w" * 10),
                size=10,
                kind="texture",
                effective=True,
                decision="omit",
            )
            plan = build_plan(
                make_request(
                    tmp,
                    [container, content, winner],
                    auth_items=[complete_authorization(winner.asset_id)],
                )
            )
            self.assertIn("omit_effective_winner", codes(plan))
            self.assertIn(
                "Data Files/Textures/win.dds",
                {e.target_path for e in plan.entries},
            )

    def test_required_plugin_cannot_be_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            content.decision = "omit"
            content.effective = False
            content.shadowed_by = asset.asset_id
            plan = build_plan(
                make_request(
                    tmp,
                    [container, content, asset],
                    auth_items=[complete_authorization(content.asset_id)],
                )
            )
            self.assertIn("omit_required_plugin", codes(plan))
            self.assertIn(
                "Data Files/Morrowind.esm", {e.target_path for e in plan.entries}
            )


class ArchiveTests(unittest.TestCase):
    def test_archive_member_is_not_staged_loose(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            member = member_row(container, member_path="meshes/m/a.nif", size=40)
            plan = build_plan(make_request(tmp, [container, content, asset, member]))
            self.assertEqual(codes(plan), [])
            self.assertEqual(plan.required_bytes, 180)
            self.assertNotIn(
                "Data Files/meshes/m/a.nif",
                {entry.target_path for entry in plan.entries},
            )

    def test_member_transform_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            member = member_row(
                container,
                member_path="meshes/m/a.nif",
                size=40,
                decision="transform",
                effective=False,
                shadowed_by=container.asset_id,
            )
            plan = build_plan(make_request(tmp, [container, content, asset, member]))
            self.assertIn("bsa_member_decision_forbidden", codes(plan))

    def test_container_omission_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            container.decision = "omit"
            plan = build_plan(make_request(tmp, [container, content, asset]))
            self.assertIn("archive_omission_forbidden", codes(plan))

    def test_archive_not_in_declared_order(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            extra = container_row(
                relative_path="Extra.bsa",
                source_path=write_file(tmp, "src/Extra.bsa", b"E" * 10),
                size=10,
                layer_index=0,
            )
            plan = build_plan(
                make_request(tmp, [container, content, asset, extra])
            )
            self.assertIn("order_invalid", codes(plan))

    def test_duplicate_archive_row_for_same_physical_file_is_coalesced(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            # A data directory that contains the same BSA emits an archive-kind
            # loose row for the same physical file.
            duplicate = loose_row(
                relative_path="Morrowind.bsa",
                source_path=bsa,
                size=100,
                layer_index=5,
                kind="archive",
                effective=True,
            )
            plan = build_plan(
                make_request(tmp, [container, content, asset, duplicate])
            )
            self.assertNotIn("order_invalid", codes(plan))
            containers = [
                entry for entry in plan.entries if entry.role == "container"
            ]
            self.assertEqual(len(containers), 1)
            self.assertEqual(len(containers[0].asset_ids), 2)
            self.assertTrue(
                any("coalesced by physical file identity" in w for w in plan.warnings)
            )


class OrderTests(unittest.TestCase):
    def test_missing_content_entry_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(
                make_request(
                    tmp,
                    rows,
                    content=("Morrowind.esm", "Missing.esp"),
                    compat_names=["Morrowind.esm", "Missing.esp"],
                )
            )
            self.assertIn("order_invalid", codes(plan))

    def test_duplicate_content_entry_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(
                make_request(
                    tmp, rows, content=("Morrowind.esm", "Morrowind.esm")
                )
            )
            self.assertIn("order_invalid", codes(plan))

    def test_plugin_transform_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            content.decision = "transform"
            content.output_path = "build/Morrowind.esm"
            content.output_bytes = 50
            content.output_sha256 = sha256_bytes(b"e" * 50)
            build = write_file(tmp, "build/Morrowind.esm", b"e" * 50)
            plan = build_plan(
                make_request(
                    tmp,
                    [container, content, asset],
                    transform_root=tmp,
                )
            )
            self.assertIn("order_invalid", codes(plan))
            self.assertTrue(build.is_file())

    def test_content_order_is_preserved_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            second = loose_row(
                relative_path="Second.esp",
                source_path=write_file(tmp, "src/Second.esp", b"s" * 12),
                size=12,
                kind="plugin",
            )
            plan = build_plan(
                make_request(
                    tmp,
                    [container, content, asset, second],
                    content=("Morrowind.esm", "Second.esp"),
                    compat_names=["Morrowind.esm", "Second.esp"],
                )
            )
            self.assertEqual(codes(plan), [])
            self.assertEqual(
                [item["name"] for item in plan.content_order],
                ["Morrowind.esm", "Second.esp"],
            )


class CollisionTests(unittest.TestCase):
    def test_exact_target_collision_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, _ = base_rows(bsa, esm, texture)
            first = loose_row(
                relative_path="Textures/same.dds",
                source_path=write_file(tmp, "src/same1.dds", b"1" * 10),
                size=10,
                layer_index=1,
            )
            second = loose_row(
                relative_path="Textures/same.dds",
                source_path=write_file(tmp, "src/same2.dds", b"2" * 10),
                size=10,
                layer_index=2,
            )
            plan = build_plan(make_request(tmp, [container, content, first, second]))
            self.assertIn("target_collision", codes(plan))

    def test_case_collision_with_unproven_filesystem_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            variant = loose_row(
                relative_path="textures/A.DDS",
                source_path=write_file(tmp, "src/upper.dds", b"u" * 5),
                size=5,
                layer_index=2,
            )
            plan = build_plan(
                make_request(tmp, [container, content, asset, variant], target_mode=None)
            )
            self.assertIn("target_filesystem_unproven", codes(plan))
            self.assertIn("target_case_fold_unproven", codes(plan))

    def test_case_collision_is_allowed_when_filesystem_is_proven_sensitive(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            variant = loose_row(
                relative_path="textures/A.DDS",
                source_path=write_file(tmp, "src/upper.dds", b"u" * 5),
                size=5,
                layer_index=2,
            )
            plan = build_plan(make_request(tmp, [container, content, asset, variant]))
            self.assertEqual(codes(plan), [])

    def test_case_collision_is_blocked_when_filesystem_is_insensitive(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            variant = loose_row(
                relative_path="textures/A.DDS",
                source_path=write_file(tmp, "src/upper.dds", b"u" * 5),
                size=5,
                layer_index=2,
            )
            plan = build_plan(
                make_request(
                    tmp,
                    [container, content, asset, variant],
                    target_mode="case_insensitive",
                )
            )
            self.assertIn("target_case_collision", codes(plan))

    def test_file_directory_prefix_conflict_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            file_row = loose_row(
                relative_path="Textures/group",
                source_path=write_file(tmp, "src/group", b"g" * 4),
                size=4,
                layer_index=1,
            )
            child_row = loose_row(
                relative_path="Textures/group/a.dds",
                source_path=write_file(tmp, "src/group-a.dds", b"c" * 4),
                size=4,
                layer_index=1,
            )
            plan = build_plan(
                make_request(tmp, [container, content, asset, file_row, child_row])
            )
            self.assertIn("target_prefix_conflict", codes(plan))

    def test_unsafe_target_path_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            evil = loose_row(
                relative_path="../evil.dds",
                source_path=write_file(tmp, "src/evil.dds", b"x" * 4),
                size=4,
                layer_index=1,
            )
            plan = build_plan(make_request(tmp, [container, content, asset, evil]))
            self.assertIn("unsafe_target_path", codes(plan))


class GateTests(unittest.TestCase):
    def test_unproven_target_filesystem_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(make_request(tmp, rows, target_mode=None))
            self.assertIn("target_filesystem_unproven", codes(plan))

    def test_target_filesystem_for_other_device_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(
                make_request(tmp, rows, target_serial="OTHER-DEVICE")
            )
            self.assertIn("target_filesystem_wrong_device", codes(plan))

    def test_missing_compatibility_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(make_request(tmp, rows, compatibility=False))
            self.assertIn("compatibility_unverified", codes(plan))

    def test_unverified_plugin_compatibility_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(
                make_request(tmp, rows, compat_status="needs_device_test")
            )
            self.assertIn("compatibility_not_verified", codes(plan))

    def test_invalid_device_serial_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(make_request(tmp, rows, serial="any"))
            self.assertIn("device_serial_invalid", codes(plan))

    def test_budget_over_target_is_advisory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(
                make_request(tmp, rows, policy=small_policy(target_max=100))
            )
            self.assertNotIn("budget_exceeds_target", codes(plan))
            self.assertFalse(plan.budget["within_target"])
            self.assertTrue(
                any("advisory planning target" in warning for warning in plan.warnings)
            )

    def test_budget_over_free_space_minus_reserve_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(
                make_request(
                    tmp, rows, policy=small_policy(free=200, reserve=50)
                )
            )
            self.assertIn("insufficient_free_space", codes(plan))

    def test_missing_free_space_measurement_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(*base_sources(tmp))
            plan = build_plan(
                make_request(
                    tmp,
                    rows,
                    policy=BudgetPolicy(
                        target_min_bytes=0, target_max_bytes=100_000
                    ),
                )
            )
            self.assertIn("free_space_unmeasured", codes(plan))

    def test_hash_mismatch_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            asset.sha256 = "0" * 64
            plan = build_plan(make_request(tmp, [container, content, asset]))
            self.assertIn("source_hash_mismatch", codes(plan))

    def test_hash_match_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            asset.sha256 = sha256_bytes(b"t" * 30)
            plan = build_plan(make_request(tmp, [container, content, asset]))
            self.assertEqual(codes(plan), [])
            self.assertEqual(plan.hash_coverage["matched"], 1)


class TransformTests(unittest.TestCase):
    def test_transform_uses_output_file_and_keeps_target_name(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            transformed = write_file(tmp, "build/textures/resized.dds", b"R" * 12)
            row = loose_row(
                relative_path="Textures/resized.dds",
                source_path=write_file(tmp, "src/resized.dds", b"O" * 20),
                size=20,
                kind="texture",
                decision="transform",
                output_path="build/textures/resized.dds",
                output_bytes=12,
                output_sha256=sha256_bytes(b"R" * 12),
            )
            plan = build_plan(
                make_request(
                    tmp,
                    [container, content, asset, row],
                    transform_root=tmp,
                )
            )
            self.assertEqual(codes(plan), [])
            entry = next(
                item
                for item in plan.entries
                if item.target_path == "Data Files/Textures/resized.dds"
            )
            self.assertEqual(entry.copy_mode, "transform-copy")
            self.assertEqual(entry.bytes, 12)
            self.assertEqual(entry.source_path, str(transformed))
            self.assertEqual(entry.origin_source_path, row.source_path)

    def test_missing_transform_output_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            row = loose_row(
                relative_path="Textures/resized.dds",
                source_path=write_file(tmp, "src/resized.dds", b"O" * 20),
                size=20,
                kind="texture",
                decision="transform",
                output_path="build/missing.dds",
                output_bytes=12,
                output_sha256=sha256_bytes(b"R" * 12),
            )
            plan = build_plan(
                make_request(
                    tmp, [container, content, asset, row], transform_root=tmp
                )
            )
            self.assertIn("transform_output_missing", codes(plan))

    def test_transform_without_declared_hash_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            write_file(tmp, "build/out.dds", b"R" * 12)
            row = loose_row(
                relative_path="Textures/out.dds",
                source_path=write_file(tmp, "src/out.dds", b"O" * 20),
                size=20,
                kind="texture",
                decision="transform",
                output_path="build/out.dds",
                output_bytes=12,
                output_sha256=None,
            )
            plan = build_plan(
                make_request(
                    tmp, [container, content, asset, row], transform_root=tmp
                )
            )
            self.assertIn("transform_output_incomplete", codes(plan))

    def test_absolute_transform_output_is_refused_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            container, content, asset = base_rows(bsa, esm, texture)
            output = write_file(tmp, "build/out.dds", b"R" * 12)
            row = loose_row(
                relative_path="Textures/out.dds",
                source_path=write_file(tmp, "src/out.dds", b"O" * 20),
                size=20,
                kind="texture",
                decision="transform",
                output_path=str(output),
                output_bytes=12,
                output_sha256=sha256_bytes(b"R" * 12),
            )
            plan = build_plan(
                make_request(
                    tmp, [container, content, asset, row], transform_root=tmp
                )
            )
            self.assertIn("transform_output_absolute", codes(plan))


class ManifestTests(unittest.TestCase):
    def test_duplicate_asset_id_is_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa, esm, texture = base_sources(tmp)
            rows = base_rows(bsa, esm, texture)
            duplicated = [row.to_json() for row in rows]
            duplicated.append(duplicated[2])
            manifest = write_manifest(tmp / "manifest.jsonl", duplicated)
            order = write_order(
                tmp / "order.json",
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
            )
            request = PlanRequest(
                manifest_path=manifest,
                order_path=order,
                device_serial=SERIAL,
                policy=small_policy(),
                target_filesystem=TargetFilesystem.unknown(),
                compatibility=None,
            )
            plan = build_plan(request)
            self.assertIn("invalid_manifest", codes(plan))

    def test_unknown_container_reference_is_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            row = loose_row(
                relative_path="a.dds",
                source_path=write_file(tmp, "src/a.dds", b"a"),
                size=1,
            ).to_json()
            row["container_id"] = "missing-container"
            row["member_path"] = "a.dds"
            manifest = write_manifest(tmp / "manifest.jsonl", [row])
            dataset = load_manifest(manifest)
            self.assertFalse(dataset.valid)
            self.assertTrue(
                any("unknown container" in error for error in dataset.errors)
            )


if __name__ == "__main__":
    unittest.main()
