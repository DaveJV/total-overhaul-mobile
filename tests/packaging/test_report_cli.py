from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from packaging.cli import main
from packaging.model import Blocker, StagingPlan
from packaging.report import render_report, write_outputs

from fixtures import (
    container_row,
    loose_row,
    write_compat,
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
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
            )
            out = tmp / "out"
            code = main(
                [
                    "plan",
                    "--manifest",
                    str(manifest),
                    "--order",
                    str(order),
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
                fallback_archives=["Morrowind.bsa"],
                content=["Morrowind.esm"],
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
