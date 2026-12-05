from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from packaging.cli import main
from packaging.model import Blocker, StagingPlan
from packaging.report import render_report, write_outputs

from pkg_fixtures import (
    container_row,
    default_mappings,
    loose_row,
    write_compat,
    write_config_plan,
    write_file,
    write_manifest,
    write_order,
    write_target_fs,
)

SERIAL = "TEST-SERIAL"


class ReportTests(unittest.TestCase):
    def test_report_states_not_certified_and_no_deployment(self) -> None:
        plan = StagingPlan(
            generated_at="2026-12-05T00:00:00Z",
            device_serial=SERIAL,
            blockers=[Blocker("target_collision", "synthetic collision")],
        )
        text = render_report(plan)
        self.assertIn("not certified", text)
        self.assertIn("Deployment enabled: **false**", text)
        self.assertIn("target_collision", text)

    def test_write_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            plan = StagingPlan(
                generated_at="2026-12-05T00:00:00Z",
                device_serial=SERIAL,
            )
            paths = write_outputs(plan, Path(temp) / "out")
            self.assertTrue(Path(paths["plan"]).is_file())
            self.assertTrue(Path(paths["report"]).is_file())

    def test_report_renders_layout_engine_exclusions_and_projection(self) -> None:
        plan = StagingPlan(
            generated_at="2026-12-05T00:00:00Z",
            device_serial=SERIAL,
            target_root="/storage/emulated/0/OpenMW",
        )
        plan.layer_order = [
            {
                "target_relative": "Data Files",
                "kind": "game",
            },
            {
                "target_relative": "mod-0000",
                "kind": "mod",
            },
        ]
        plan.excluded_engine_assets = [
            {
                "relative_path": "builtin.omwscripts",
                "kind": "plugin",
                "bytes": 4,
                "reason": "PC engine builtin",
            }
        ]
        plan.omission_requests = [
            {
                "relative_path": "Textures/old.dds",
                "bytes": 10,
                "authorization_present": True,
                "applied": False,
            }
        ]
        plan.shadow_projection = {
            "target_filesystem_mode": "case_sensitive",
            "conditional_count": 1,
            "eligible_count": 0,
            "candidates": [
                {
                    "relative_path": "Textures/old.dds",
                    "winner_relative_path": "Textures/new.dds",
                    "required_proofs": ["engine_lookup_equivalence_proven"],
                }
            ],
            "withheld": [
                {
                    "relative_path": "Example.esp",
                    "disqualifiers": ["plugin_asset"],
                }
            ],
        }
        text = render_report(plan)
        self.assertIn("/storage/emulated/0/OpenMW", text)
        self.assertIn("Ordered target layers", text)
        self.assertIn("Excluded desktop engine assets", text)
        self.assertIn("Deferred omission requests", text)
        self.assertIn("Shadow omission projection", text)
        self.assertIn("no omission applied: true", text)


class CliTests(unittest.TestCase):
    def test_deploy_is_refused(self) -> None:
        self.assertEqual(main(["deploy", "--serial", SERIAL]), 2)

    def test_plan_cli_without_target_proof_is_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa = write_file(tmp, "src/Morrowind.bsa", b"M" * 100)
            esm = write_file(tmp, "src/Morrowind.esm", b"e" * 50)
            rows = [
                container_row(
                    relative_path="Morrowind.bsa", source_path=bsa, size=100
                ),
                loose_row(
                    relative_path="Morrowind.esm",
                    source_path=esm,
                    size=50,
                    kind="plugin",
                ),
            ]
            manifest = write_manifest(tmp / "manifest.jsonl", rows)
            order = write_order(
                tmp / "order.json",
                data_dirs=[str(tmp / "src")],
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
            )
            layout = write_config_plan(
                tmp / "config-plan.json",
                mappings=default_mappings([tmp / "src"]),
            )
            out = tmp / "out"
            code = main(
                [
                    "plan",
                    "--manifest",
                    str(manifest),
                    "--order",
                    str(order),
                    "--layout",
                    str(layout),
                    "--serial",
                    SERIAL,
                    "--free-bytes",
                    "100000",
                    "--measured-at",
                    "2026-12-05T00:00:00Z",
                    "--target-min-gib",
                    "0",
                    "--target-gib",
                    "1",
                    "--reserve-gib",
                    "0",
                    "--out",
                    str(out),
                ]
            )
            self.assertEqual(code, 1)
            self.assertTrue((out / "packaging-report.md").is_file())
            self.assertIn(
                "target_filesystem_unproven",
                (out / "packaging-report.md").read_text(encoding="utf-8"),
            )

    def test_plan_cli_with_fixture_evidence_is_clear(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            bsa = write_file(tmp, "src/Morrowind.bsa", b"M" * 100)
            esm = write_file(tmp, "src/Morrowind.esm", b"e" * 50)
            rows = [
                container_row(
                    relative_path="Morrowind.bsa", source_path=bsa, size=100
                ),
                loose_row(
                    relative_path="Morrowind.esm",
                    source_path=esm,
                    size=50,
                    kind="plugin",
                ),
            ]
            manifest = write_manifest(tmp / "manifest.jsonl", rows)
            order = write_order(
                tmp / "order.json",
                data_dirs=[str(tmp / "src")],
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
            )
            layout = write_config_plan(
                tmp / "config-plan.json",
                mappings=default_mappings([tmp / "src"]),
            )
            target = write_target_fs(tmp / "target-fs.json", serial=SERIAL)
            compat = write_compat(tmp / "compat.json", names=["Morrowind.esm"])
            out = tmp / "out"
            code = main(
                [
                    "plan",
                    "--manifest",
                    str(manifest),
                    "--order",
                    str(order),
                    "--layout",
                    str(layout),
                    "--serial",
                    SERIAL,
                    "--free-bytes",
                    "100000",
                    "--measured-at",
                    "2026-12-05T00:00:00Z",
                    "--target-min-gib",
                    "0",
                    "--target-gib",
                    "1",
                    "--reserve-gib",
                    "0",
                    "--target-fs",
                    str(target),
                    "--compatibility",
                    str(compat),
                    "--out",
                    str(out),
                ]
            )
            self.assertEqual(code, 0)
            report = (out / "packaging-report.md").read_text(encoding="utf-8")
            self.assertIn("Status: **planning_clear**", report)
            self.assertIn("Deployment enabled: **false**", report)


if __name__ == "__main__":
    unittest.main()
