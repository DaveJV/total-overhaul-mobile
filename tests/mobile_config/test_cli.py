from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from mobile_config.cli import main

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
