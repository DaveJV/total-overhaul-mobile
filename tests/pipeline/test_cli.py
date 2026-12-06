from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from pipeline_fixtures import make_fixture, write_config

from total_overhaul_mobile import __version__
from total_overhaul_mobile.cli import main


class CliTests(unittest.TestCase):
    def test_package_version_is_the_beta_value(self) -> None:
        self.assertEqual(__version__, "0.2.0b1")

    def test_help_without_command_is_zero(self) -> None:
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            self.assertEqual(main([]), 0)
        self.assertIn("Total Overhaul Mobile", stream.getvalue())

    def test_missing_config_build_fails_clearly(self) -> None:
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            self.assertEqual(main(["build", "--json"]), 2)
        payload = json.loads(stream.getvalue())
        self.assertEqual(payload["status"], "error")
        self.assertIn("missing required configuration key", payload["error"])

    def test_stage_build_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture = make_fixture(root)
            config_path = write_config(root / "config.toml", fixture)
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                self.assertEqual(
                    main(
                        [
                            "build",
                            "--config",
                            str(config_path),
                            "--staging",
                            str(root / "cli-out"),
                            "--json",
                        ]
                    ),
                    0,
                )
            result = json.loads(stream.getvalue())
            bundle = Path(result["bundle_dir"])
            verify_stream = io.StringIO()
            with contextlib.redirect_stdout(verify_stream):
                self.assertEqual(main(["verify", "--bundle", str(bundle), "--json"]), 0)
            verified = json.loads(verify_stream.getvalue())
            self.assertEqual(verified["status"], "pass")


if __name__ == "__main__":
    unittest.main()
