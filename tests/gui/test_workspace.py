"""AC7: GUI-written TOML round-trips through the real load_config."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.gui import workspace
from total_overhaul_mobile.pipeline.config import load_config


class WriteTomlRoundTripTests(unittest.TestCase):
    def test_round_trips_through_load_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile_dir = root / "profile"
            profile_dir.mkdir()
            config_file = profile_dir / "openmw.cfg"
            config_file.write_text('data="Data Files"\n', encoding="utf-8")
            staging = root / "staging dir with spaces"
            staging.mkdir()
            clearance = root / "clearance.json"
            clearance.write_text("{}", encoding="utf-8")
            extra_source = root / "extra.txt"
            extra_source.write_text("extra", encoding="utf-8")

            values = {
                "source.config": str(config_file),
                "layout.target_root": "/storage/emulated/0/TOM/OpenMW",
                "layout.prefix": "mod-",
                "build.preset": "quality",
                "build.engine": "andiweli-0.51.0-20",
                "build.texture_tier": 1024,
                "build.budget_gib": 42.5,
                "build.reserve_gib": 10.0,
                "build.local_reserve_gib": 2.0,
                "build.atlas_policy": "keep-original",
                "build.compatibility": str(clearance),
                "build.verify_resume_hashes": True,
                "build.extra_files": [f"README.txt={extra_source}"],
                "output.staging": str(staging),
            }
            toml_path = root / "tom.toml"
            workspace.write_toml(toml_path, values)

            resolved = load_config(toml_path)

            self.assertEqual(
                resolved.get("source.config"), str(config_file.resolve())
            )
            self.assertEqual(
                resolved.get("output.staging"), str(staging.resolve())
            )
            self.assertEqual(
                resolved.get("build.compatibility"), str(clearance.resolve())
            )
            self.assertEqual(resolved.get("layout.target_root"), "/storage/emulated/0/TOM/OpenMW")
            self.assertEqual(resolved.get("build.preset"), "quality")
            self.assertEqual(resolved.get("build.texture_tier"), 1024)
            self.assertAlmostEqual(resolved.get("build.budget_gib"), 42.5)
            self.assertIs(resolved.get("build.verify_resume_hashes"), True)
            self.assertEqual(
                resolved.get("build.extra_files"),
                [f"README.txt={extra_source.resolve()}"],
            )

    def test_none_values_are_omitted_so_defaults_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            toml_path = Path(tmp) / "tom.toml"
            workspace.write_toml(toml_path, {"build.preset": "balanced", "build.encoder": None})
            resolved = load_config(toml_path)
            self.assertEqual(resolved.get("build.preset"), "balanced")
            self.assertIsNone(resolved.get("build.encoder"))

    def test_backslash_paths_round_trip(self) -> None:
        # Windows paths contain backslashes, which a naive TOML writer could
        # mangle as escape sequences.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clearance = root / "clearance.json"
            clearance.write_text("{}", encoding="utf-8")
            toml_path = root / "tom.toml"
            workspace.write_toml(toml_path, {"build.compatibility": str(clearance)})
            resolved = load_config(toml_path)
            self.assertEqual(resolved.get("build.compatibility"), str(clearance.resolve()))


class WorkspaceStateTests(unittest.TestCase):
    def test_load_returns_none_when_absent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(workspace.load(Path(tmp) / "workspace.json"))

    def test_save_and_load_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "workspace.json"
            state = workspace.WorkspaceState(
                config_path="C:/x/tom.toml",
                last_build_result={"files": 3},
                resume_offered=True,
            )
            workspace.save(path, state)
            loaded = workspace.load(path)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.config_path, "C:/x/tom.toml")
            self.assertEqual(loaded.last_build_result, {"files": 3})
            self.assertTrue(loaded.resume_offered)


if __name__ == "__main__":
    unittest.main()
