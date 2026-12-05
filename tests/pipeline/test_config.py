from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.mobile_config.override import default_owned_config_dir
from total_overhaul_mobile.paths import posix_paths_overlap
from total_overhaul_mobile.pipeline.config import ConfigError, load_config


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config_dir = self.root / "cfg"
        self.config_dir.mkdir()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write(self, text: str) -> Path:
        path = self.config_dir / "config.toml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_precedence_cli_beats_file_beats_default(self) -> None:
        path = self.write(
            """
[build]
preset = "quality"
budget_gib = 5

[output]
staging = "out"
"""
        )
        config = load_config(
            path,
            {"build.preset": "battery"},
            cwd=self.root,
        )
        self.assertEqual(config.get("build.preset"), "battery")
        self.assertEqual(config.sources["build.preset"], "cli")
        self.assertEqual(config.get("build.budget_gib"), 5)
        self.assertEqual(config.sources["build.budget_gib"], "file")
        self.assertEqual(config.get("build.reserve_gib"), 10.0)
        self.assertEqual(config.sources["build.reserve_gib"], "default")

    def test_relative_toml_path_resolves_against_toml_directory(self) -> None:
        path = self.write(
            """
[output]
staging = "generated"
"""
        )
        config = load_config(path, cwd=self.root)
        self.assertEqual(
            Path(str(config.get("output.staging"))),
            (self.config_dir / "generated").resolve(),
        )

    def test_cli_relative_path_resolves_against_cwd(self) -> None:
        config = load_config(None, {"output.staging": "cli-out"}, cwd=self.root)
        self.assertEqual(
            Path(str(config.get("output.staging"))), (self.root / "cli-out").resolve()
        )

    def test_target_root_is_a_device_path_and_not_resolved(self) -> None:
        path = self.write(
            """
[layout]
target_root = "/storage/emulated/0/OpenMW"
"""
        )
        config = load_config(path, cwd=self.root)
        self.assertEqual(
            config.get("layout.target_root"), "/storage/emulated/0/OpenMW"
        )

    def test_unknown_key_is_refused(self) -> None:
        path = self.write(
            """
[build]
preset = "balanced"
surprise = true
"""
        )
        with self.assertRaises(ConfigError):
            load_config(path)

    def test_secret_like_key_is_refused(self) -> None:
        path = self.write(
            """
[deploy]
pairing_code = "123456"
"""
        )
        with self.assertRaises(ConfigError):
            load_config(path)

    def test_environment_variables_are_ignored(self) -> None:
        path = self.write(
            """
[build]
preset = "balanced"
"""
        )
        previous = os.environ.get("ANDROID_SERIAL")
        os.environ["ANDROID_SERIAL"] = "ENV-DEVICE"
        try:
            config = load_config(path, cwd=self.root)
        finally:
            if previous is None:
                os.environ.pop("ANDROID_SERIAL", None)
            else:
                os.environ["ANDROID_SERIAL"] = previous
        self.assertIsNone(config.get("deploy.serial"))

    def test_resolved_config_records_sources(self) -> None:
        path = self.write(
            """
[build]
preset = "quality"
"""
        )
        config = load_config(path, {"build.preset": "battery"}, cwd=self.root)
        payload = config.to_json()
        self.assertEqual(payload["schema"], "resolved-config-1")
        self.assertEqual(payload["sources"]["build.preset"], "cli")
        self.assertEqual(payload["sources"]["build.reserve_gib"], "default")
        json.dumps(payload)

    def test_invalid_enum_is_refused(self) -> None:
        path = self.write(
            """
[build]
atlas_policy = "whatever"
"""
        )
        with self.assertRaises(ConfigError):
            load_config(path)


class ExampleConfigLayoutTests(unittest.TestCase):
    def test_checked_in_layout_is_a_scoped_target_with_a_sibling_config(self) -> None:
        import tomllib

        example = Path(__file__).resolve().parents[2] / "config.example.toml"
        document = tomllib.loads(example.read_text(encoding="utf-8"))
        target = document["layout"]["target_root"]
        config = default_owned_config_dir(target)
        self.assertEqual(target, "/storage/emulated/0/TOM/OpenMW")
        self.assertEqual(config, "/storage/emulated/0/TOM/OpenMW-config")
        self.assertFalse(posix_paths_overlap(target, config))
        self.assertNotEqual(
            target,
            "/storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW",
        )


if __name__ == "__main__":
    unittest.main()
