from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.mobile_config.cli import main

from mc_fixtures import TARGET_ROOT


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.game = self.root / "game"
        self.game.mkdir()
        (self.game / "Morrowind.esm").write_text("m", encoding="utf-8")
        (self.game / "Morrowind.bsa").write_text("b", encoding="utf-8")
        self.cfg = self.root / "cfg"
        self.cfg.mkdir()
        (self.cfg / "openmw.cfg").write_text(
            "\n".join(
                [
                    "fallback-archive=Morrowind.bsa",
                    f'data="{self.game}"',
                    "content=Morrowind.esm",
                    "encoding=win1252",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        self.out = self.root / "out"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_generate_dry_run(self) -> None:
        code = main(
            [
                "generate",
                "--config-dir",
                str(self.cfg),
                "--target-root",
                TARGET_ROOT,
                "--out",
                str(self.out),
                "--free-space-gib",
                "100",
                "--dry-run",
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        self.assertFalse(self.out.exists())

    def test_generate_then_validate(self) -> None:
        code = main(
            [
                "generate",
                "--config-dir",
                str(self.cfg),
                "--target-root",
                TARGET_ROOT,
                "--out",
                str(self.out),
                "--free-space-gib",
                "100",
            ]
        )
        self.assertEqual(code, 0, self.out)
        code = main(["validate", "--dir", str(self.out), "--json"])
        self.assertEqual(code, 0)
        (self.out / "openmw.cfg").write_text("content=Other.esp\n", encoding="utf-8")
        code = main(["validate", "--dir", str(self.out)])
        self.assertEqual(code, 1)

    def test_explicit_override_writes_a_candidate(self) -> None:
        out = self.root / "explicit"
        code = main(
            [
                "explicit-override",
                "--target-root",
                TARGET_ROOT,
                "--layer",
                "Data Files",
                "--layer",
                "mod-0000",
                "--content",
                "Morrowind.esm",
                "--fallback-archive",
                "Morrowind.bsa",
                "--user-config-dir",
                f"{TARGET_ROOT}-test-config",
                "--out",
                str(out),
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        text = (out / "openmw.cfg").read_text(encoding="utf-8")
        self.assertIn(f'data="{TARGET_ROOT}/Data Files"', text)
        self.assertIn(f'data="{TARGET_ROOT}/resources/vfs-mw"', text)
        self.assertIn("replace=data", text)
        plan = json.loads((out / "override-plan.json").read_text(encoding="utf-8"))
        self.assertEqual(
            plan["install_path"], f"{TARGET_ROOT}-test-config/openmw.cfg"
        )
        self.assertEqual(plan["commandline_preference"], "commandLine")
        self.assertIn("--config", plan["commandline_value"])

    def test_explicit_override_fails_without_data_files(self) -> None:
        code = main(
            [
                "explicit-override",
                "--target-root",
                TARGET_ROOT,
                "--layer",
                "mod-0000",
                "--content",
                "Morrowind.esm",
                "--out",
                str(self.root / "explicit-bad"),
            ]
        )
        self.assertEqual(code, 1)

    def test_validate_override_against_generated_plan(self) -> None:
        code = main(
            [
                "generate",
                "--config-dir",
                str(self.cfg),
                "--target-root",
                TARGET_ROOT,
                "--out",
                str(self.out),
                "--free-space-gib",
                "100",
            ]
        )
        self.assertEqual(code, 0, self.out)
        code = main(
            [
                "validate-override",
                "--plan",
                str(self.out / "config-plan.json"),
                "--json",
            ]
        )
        self.assertEqual(code, 0)
        override = self.out / "openmw-user-override.cfg"
        override.write_text(
            override.read_text(encoding="utf-8").replace("replace=data\n", ""),
            encoding="utf-8",
        )
        code = main(
            [
                "validate-override",
                "--plan",
                str(self.out / "config-plan.json"),
            ]
        )
        self.assertEqual(code, 1)

    def test_missing_artifacts_is_an_error(self) -> None:
        code = main(["validate", "--dir", str(self.out)])
        self.assertEqual(code, 2)

    def test_json_error_on_bad_summary(self) -> None:
        summary = self.root / "summary.json"
        summary.write_text(json.dumps({}), encoding="utf-8")
        code = main(
            [
                "generate",
                "--summary",
                str(summary),
                "--target-root",
                TARGET_ROOT,
                "--out",
                str(self.out),
            ]
        )
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
