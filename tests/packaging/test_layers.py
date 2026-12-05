from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.packaging.budget import BudgetPolicy
from total_overhaul_mobile.packaging.gates import TargetFilesystem
from total_overhaul_mobile.packaging.plan import PlanRequest, build_plan

from pkg_fixtures import (
    TARGET_ROOT,
    default_mappings,
    loose_row,
    write_compat,
    write_config_plan,
    write_file,
    write_manifest,
    write_order,
    write_target_fs,
)

from total_overhaul_mobile.packaging.gates import CompatibilityClearance


class NestedLayerTests(unittest.TestCase):
    def test_nested_data_dir_rows_keep_their_own_layer(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            parent = tmp / "parent"
            child = parent / "child"
            root_file = write_file(parent, "root.dds", b"r" * 5)
            nested_file = write_file(child, "nested.dds", b"n" * 7)
            rows = [
                loose_row(
                    relative_path="root.dds",
                    source_path=root_file,
                    size=5,
                    layer_index=0,
                    kind="texture",
                ),
                loose_row(
                    relative_path="nested.dds",
                    source_path=nested_file,
                    size=7,
                    layer_index=1,
                    kind="texture",
                ),
                # The parent layer scanned the nested directory too, so the same
                # physical file is a second copy under the parent layer.
                loose_row(
                    relative_path="child/nested.dds",
                    source_path=nested_file,
                    size=7,
                    layer_index=0,
                    kind="texture",
                ),
            ]
            manifest = write_manifest(tmp / "manifest.jsonl", rows)
            order = write_order(
                tmp / "order.json", data_dirs=[str(parent), str(child)]
            )
            layout = write_config_plan(
                tmp / "config-plan.json",
                root=TARGET_ROOT,
                mappings=default_mappings([parent, child]),
            )
            target = TargetFilesystem.load(
                write_target_fs(tmp / "target-fs.json", serial="TEST")
            )
            compatibility = CompatibilityClearance.load(
                write_compat(tmp / "compat.json", names=[])
            )
            plan = build_plan(
                PlanRequest(
                    manifest_path=manifest,
                    order_path=order,
                    device_serial="TEST",
                    layout_path=layout,
                    policy=BudgetPolicy(
                        target_min_bytes=0,
                        target_max_bytes=1000,
                        reserve_bytes=0,
                        measured_free_bytes=1000,
                        measured_at="2026-12-05T00:00:00Z",
                    ),
                    target_filesystem=target,
                    compatibility=compatibility,
                    generated_at="2026-12-05T00:00:00Z",
                )
            )
            paths = {entry.target_path for entry in plan.entries}
            self.assertIn("Data Files/root.dds", paths)
            self.assertIn("Data Files/child/nested.dds", paths)
            self.assertIn("mod-0000/nested.dds", paths)
            self.assertEqual(len(plan.entries), 3)
            layer = {entry.target_path: entry.layer_dir for entry in plan.entries}
            self.assertEqual(layer["Data Files/child/nested.dds"], "Data Files")
            self.assertEqual(layer["mod-0000/nested.dds"], "mod-0000")
            self.assertEqual(
                plan.size_account["alias_extra_bytes"], 7
            )


if __name__ == "__main__":
    unittest.main()
