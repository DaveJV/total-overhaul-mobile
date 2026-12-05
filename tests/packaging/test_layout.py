from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.packaging.budget import BudgetPolicy
from total_overhaul_mobile.packaging.gates import CompatibilityClearance, TargetFilesystem
from total_overhaul_mobile.packaging.layout import (
    LayoutError,
    TargetLayout,
    is_engine_resource_source,
    is_pc_builtin_script,
)
from total_overhaul_mobile.packaging.plan import PlanRequest, build_plan

from pkg_fixtures import (
    TARGET_ROOT,
    container_row,
    default_mappings,
    layer_mapping,
    loose_row,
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


def pull_layout(path: Path) -> TargetLayout:
    return TargetLayout.load(path)


def request(
    tmp: Path,
    *,
    manifest: Path,
    order: Path,
    layout: Path | None,
    target_mode: str = "case_sensitive",
) -> PlanRequest:
    target = TargetFilesystem.load(
        write_target_fs(tmp / "target-fs.json", serial=SERIAL, mode=target_mode)
    )
    compat = CompatibilityClearance.load(
        write_compat(tmp / "compat.json", names=["Morrowind.esm"])
    )
    return PlanRequest(
        manifest_path=manifest,
        order_path=order,
        device_serial=SERIAL,
        layout_path=layout,
        policy=policy(),
        target_filesystem=target,
        compatibility=compat,
        generated_at="2026-12-05T00:00:00Z",
    )


def base_rows(tmp: Path, source: Path):
    bsa = write_file(source, "Morrowind.bsa", b"M" * 100)
    esm = write_file(source, "Morrowind.esm", b"e" * 50)
    return [
        container_row(relative_path="Morrowind.bsa", source_path=bsa, size=100),
        loose_row(
            relative_path="Morrowind.esm", source_path=esm, size=50, kind="plugin"
        ),
    ]


class LayoutLoaderTests(unittest.TestCase):
    def test_loads_ordered_base_game_and_mod_layers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            base = tmp / "base"
            mod = tmp / "mod"
            path = write_config_plan(
                tmp / "config-plan.json",
                mappings=default_mappings([base, mod]),
            )
            layout = pull_layout(path)
            self.assertEqual(layout.errors, [])
            self.assertEqual(layout.root, TARGET_ROOT)
            self.assertEqual(layout.base_game_source, str(base))
            self.assertEqual(layout.base_game_target, f"{TARGET_ROOT}/Data Files")
            self.assertEqual(
                [item.target_relative for item in layout.mappings],
                ["Data Files", "mod-0000"],
            )
            self.assertEqual(
                layout.mapping_for_source(str(base / "Textures/a.dds")).target_relative,
                "Data Files",
            )
            self.assertEqual(
                layout.mapping_for_source(str(mod / "Textures/a.dds")).target_relative,
                "mod-0000",
            )

    def test_nested_source_dirs_are_allowed_and_distinct(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            parent = tmp / "mods"
            child = parent / "nested"
            path = write_config_plan(
                tmp / "config-plan.json",
                mappings=default_mappings([parent, child]),
            )
            layout = pull_layout(path)
            self.assertEqual(layout.errors, [])
            self.assertTrue(
                any("nested" in warning for warning in layout.warnings),
                layout.warnings,
            )
            self.assertEqual(
                layout.mapping_for_source_root(str(parent)).target_relative,
                "Data Files",
            )
            self.assertEqual(
                layout.mapping_for_source_root(str(child)).target_relative,
                "mod-0000",
            )

    def test_target_path_must_match_root_and_relative(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            mappings = default_mappings([tmp / "src"])
            mappings[0]["target_path"] = "/wrong/Data Files"
            path = write_config_plan(tmp / "config-plan.json", mappings=mappings)
            layout = pull_layout(path)
            self.assertTrue(
                any("target_path" in error for error in layout.errors), layout.errors
            )

    def test_mod_layer_must_use_prefix_and_four_digits(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            mappings = [
                layer_mapping(tmp / "base", "Data Files", kind="game"),
                layer_mapping(tmp / "mod", "Mods/one", kind="mod"),
            ]
            path = write_config_plan(tmp / "config-plan.json", mappings=mappings)
            layout = pull_layout(path)
            self.assertTrue(
                any("target_relative" in error for error in layout.errors),
                layout.errors,
            )

    def test_engine_vfs_mapping_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            install = tmp / "install"
            engine_vfs = install / "resources" / "vfs"
            mappings = [
                layer_mapping(tmp / "base", "Data Files", kind="game"),
                layer_mapping(engine_vfs, "mod-0000", kind="mod"),
            ]
            path = write_config_plan(
                tmp / "config-plan.json",
                mappings=mappings,
                excluded=[{"source_path": str(engine_vfs), "reason": "engine"}],
                engine_vfs_dir=str(engine_vfs),
            )
            layout = pull_layout(path)
            self.assertTrue(
                any("engine resources" in error for error in layout.errors),
                layout.errors,
            )

    def test_engine_classification_helpers(self) -> None:
        self.assertTrue(is_pc_builtin_script("builtin.omwscripts"))
        self.assertTrue(is_pc_builtin_script("scripts/builtin.omwscripts"))
        self.assertFalse(is_pc_builtin_script("MyMod.omwscripts"))
        self.assertTrue(
            is_engine_resource_source(
                "C:/Games/OpenMW/resources/vfs-mw/scripts/foo.lua", None
            )
        )
        self.assertFalse(
            is_engine_resource_source("C:/Games/Mods/mod/Textures/a.dds", None)
        )


class LayoutPlanTests(unittest.TestCase):
    def test_plan_keeps_one_ordered_layer_per_source_dir(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            base = tmp / "base"
            mod = tmp / "mod"
            rows = base_rows(tmp, base)
            rows.append(
                loose_row(
                    relative_path="Textures/mod.dds",
                    source_path=write_file(mod, "Textures/mod.dds", b"t" * 30),
                    size=30,
                    layer_index=2,
                    kind="texture",
                )
            )
            manifest = write_manifest(tmp / "manifest.jsonl", rows)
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
            plan = build_plan(
                request(tmp, manifest=manifest, order=order, layout=layout)
            )
            self.assertEqual(
                [item["target_relative"] for item in plan.layer_order],
                ["Data Files", "mod-0000"],
            )
            paths = {entry.target_path for entry in plan.entries}
            self.assertEqual(
                paths,
                {
                    "Data Files/Morrowind.bsa",
                    "Data Files/Morrowind.esm",
                    "mod-0000/Textures/mod.dds",
                },
            )
            self.assertFalse(any(path.startswith("Textures/") for path in paths))

    def test_archive_container_uses_its_source_layer(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            base = tmp / "base"
            mod = tmp / "mod"
            rows = base_rows(tmp, base)
            mod_bsa = write_file(mod, "ModArchive.bsa", b"Z" * 25)
            rows.append(
                container_row(
                    relative_path="ModArchive.bsa",
                    source_path=mod_bsa,
                    size=25,
                    layer_index=0,
                )
            )
            manifest = write_manifest(tmp / "manifest.jsonl", rows)
            order = write_order(
                tmp / "order.json",
                data_dirs=[str(base), str(mod)],
                fallback_archives=["Morrowind.bsa", "ModArchive.bsa"],
                content=["Morrowind.esm"],
            )
            layout = write_config_plan(
                tmp / "config-plan.json",
                mappings=default_mappings([base, mod]),
            )
            plan = build_plan(
                request(tmp, manifest=manifest, order=order, layout=layout)
            )
            container = next(
                entry for entry in plan.entries if entry.relative_path == "ModArchive.bsa"
            )
            self.assertEqual(container.target_path, "mod-0000/ModArchive.bsa")
            self.assertEqual(container.layer_dir, "mod-0000")

    def test_missing_layout_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(tmp, tmp / "src")
            manifest = write_manifest(tmp / "manifest.jsonl", rows)
            order = write_order(
                tmp / "order.json",
                data_dirs=[str(tmp / "src")],
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
            )
            plan = build_plan(
                request(tmp, manifest=manifest, order=order, layout=None)
            )
            self.assertIn("layout_missing", [item.code for item in plan.blockers])
            self.assertEqual(plan.entries, [])

    def test_order_and_layout_disagreement_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            base = tmp / "base"
            mod = tmp / "mod"
            rows = base_rows(tmp, base)
            rows.append(
                loose_row(
                    relative_path="Textures/mod.dds",
                    source_path=write_file(mod, "Textures/mod.dds", b"t" * 30),
                    size=30,
                    layer_index=2,
                    kind="texture",
                )
            )
            manifest = write_manifest(tmp / "manifest.jsonl", rows)
            order = write_order(
                tmp / "order.json",
                data_dirs=[str(mod), str(base)],
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
            )
            layout = write_config_plan(
                tmp / "config-plan.json",
                mappings=default_mappings([base, mod]),
            )
            plan = build_plan(
                request(tmp, manifest=manifest, order=order, layout=layout)
            )
            self.assertIn("layout_order_mismatch", [b.code for b in plan.blockers])

    def test_unmapped_asset_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            base = tmp / "base"
            rows = base_rows(tmp, base)
            rows.append(
                loose_row(
                    relative_path="Textures/stray.dds",
                    source_path=write_file(tmp / "stray", "Textures/stray.dds", b"t" * 30),
                    size=30,
                    layer_index=2,
                    kind="texture",
                )
            )
            manifest = write_manifest(tmp / "manifest.jsonl", rows)
            order = write_order(
                tmp / "order.json",
                data_dirs=[str(base)],
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
            )
            layout = write_config_plan(
                tmp / "config-plan.json",
                mappings=default_mappings([base]),
            )
            plan = build_plan(
                request(tmp, manifest=manifest, order=order, layout=layout)
            )
            self.assertIn("layout_unmapped_asset", [b.code for b in plan.blockers])
            self.assertNotIn(
                "Data Files/Textures/stray.dds",
                {entry.target_path for entry in plan.entries},
            )

    def test_engine_resources_are_excluded_and_builtin_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            install = tmp / "install"
            engine_vfs = install / "resources" / "vfs"
            engine_vfs_mw = install / "resources" / "vfs-mw"
            base = tmp / "base"
            rows = base_rows(tmp, base)
            builtin = loose_row(
                relative_path="builtin.omwscripts",
                source_path=write_file(engine_vfs_mw, "builtin.omwscripts", b"B" * 40),
                size=40,
                layer_index=2,
                kind="plugin",
                effective=True,
            )
            engine_texture = loose_row(
                relative_path="Textures/engine.dds",
                source_path=write_file(engine_vfs, "Textures/engine.dds", b"E" * 20),
                size=20,
                layer_index=3,
                kind="texture",
            )
            rows.extend([builtin, engine_texture])
            manifest = write_manifest(tmp / "manifest.jsonl", rows)
            order = write_order(
                tmp / "order.json",
                data_dirs=[str(engine_vfs), str(engine_vfs_mw), str(base)],
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
            )
            layout = write_config_plan(
                tmp / "config-plan.json",
                mappings=default_mappings([base]),
                excluded=[
                    {"source_path": str(engine_vfs), "reason": "engine"},
                    {"source_path": str(engine_vfs_mw), "reason": "engine"},
                ],
                engine_vfs_dir=str(engine_vfs),
            )
            plan = build_plan(
                request(tmp, manifest=manifest, order=order, layout=layout)
            )
            codes = [blocker.code for blocker in plan.blockers]
            self.assertNotIn("builtin_script_transfer_forbidden", codes)
            self.assertTrue(
                any("builtin script" in warning for warning in plan.warnings)
            )
            paths = {entry.target_path for entry in plan.entries}
            self.assertNotIn("Data Files/builtin.omwscripts", paths)
            self.assertNotIn("Data Files/Textures/engine.dds", paths)
            excluded_ids = {item["asset_id"] for item in plan.excluded_engine_assets}
            self.assertIn(builtin.asset_id, excluded_ids)
            self.assertIn(engine_texture.asset_id, excluded_ids)

    def test_unknown_config_plan_schema_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            rows = base_rows(tmp, tmp / "src")
            manifest = write_manifest(tmp / "manifest.jsonl", rows)
            order = write_order(
                tmp / "order.json",
                data_dirs=[str(tmp / "src")],
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
            )
            path = write_config_plan(
                tmp / "config-plan.json",
                mappings=default_mappings([tmp / "src"]),
            )
            data = json.loads(path.read_text(encoding="utf-8"))
            data["schema"] = "mobile-config-plan-v0"
            path.write_text(json.dumps(data), encoding="utf-8")
            plan = build_plan(
                request(tmp, manifest=manifest, order=order, layout=path)
            )
            self.assertIn("invalid_layout", [b.code for b in plan.blockers])


if __name__ == "__main__":
    unittest.main()
