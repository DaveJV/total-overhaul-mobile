from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.mobile_config.override import (
    LAUNCHER_CONTENT_FILES,
    LAUNCHER_DATA_COMPONENTS,
    REPLACE_KEYS,
    build_explicit_override,
    build_override,
    default_owned_config_dir,
    default_user_files_dir,
)
from total_overhaul_mobile.mobile_config.paths import (
    TargetPathError,
    build_layout,
)
from total_overhaul_mobile.mobile_config.profile import SourceProfile
from total_overhaul_mobile.mobile_config.validate import parse_openmw_text, validate_override

from mc_fixtures import TARGET_ROOT, make_profile


class OverrideCandidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.synthetic = make_profile(self.root)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _layout(self):
        profile = self.synthetic.profile
        return build_layout(
            profile.data_dirs,
            target_root=TARGET_ROOT,
            engine_vfs_dir=profile.engine_vfs_dir,
            base_game_dir=str(self.synthetic.game),
        )

    def test_override_replaces_only_the_supported_lists(self) -> None:
        override = build_override(
            self.synthetic.profile,
            self._layout(),
            package="com.ast.openmw",
        )
        self.assertEqual(override.errors, [])
        self.assertEqual(override.replace, list(REPLACE_KEYS))
        self.assertNotIn("config", override.replace)
        self.assertEqual(override.groundcover, self.synthetic.profile.groundcover)
        self.assertEqual(
            override.fallback_archives, self.synthetic.profile.fallback_archives
        )

    def test_launcher_layer_is_repeated_not_dropped(self) -> None:
        override = build_override(
            self.synthetic.profile,
            self._layout(),
            package="com.ast.openmw",
        )
        for name in LAUNCHER_CONTENT_FILES:
            self.assertIn(name, override.content)
        for name in LAUNCHER_DATA_COMPONENTS:
            self.assertIn(f"/data/user/0/com.ast.openmw/files/{name}", override.data_dirs)
        self.assertIn(
            "launcher-settings.omwscripts", override.preserved_launcher_content
        )
        # Original content order is preserved before the launcher layer.
        self.assertEqual(
            override.content[: len(self.synthetic.profile.content)],
            self.synthetic.profile.content,
        )

    def test_override_parses_and_validates(self) -> None:
        override = build_override(
            self.synthetic.profile,
            self._layout(),
            package="com.ast.openmw",
        )
        parsed = parse_openmw_text(override.text)
        self.assertIsNone(parsed["error"])
        self.assertEqual(parsed["replace"], list(REPLACE_KEYS))
        self.assertNotIn(("resources", ""), parsed["unknown"])

        report = validate_override(
            text=override.text,
            expected_data_dirs=override.data_dirs,
            expected_fallback=override.fallback_archives,
            expected_content=override.content,
            expected_groundcover=override.groundcover,
            expected_encoding=self.synthetic.profile.encoding,
            expected_replace=override.replace,
            launcher_data_dirs=override.preserved_launcher_data,
            launcher_content=override.preserved_launcher_content,
        )
        self.assertEqual(report.errors, [])

    def test_commandline_fallback_uses_config_option(self) -> None:
        override = build_override(
            self.synthetic.profile,
            self._layout(),
            package="com.ast.openmw",
            user_config_dir="/sdcard/OpenMW/config",
        )
        self.assertEqual(
            override.commandline, '--config "/sdcard/OpenMW/config"'
        )
        self.assertEqual(override.config_dir, "/sdcard/OpenMW/config")

    def test_default_config_dir_is_a_tool_owned_sibling(self) -> None:
        override = build_override(
            self.synthetic.profile,
            self._layout(),
            package="com.ast.openmw",
        )
        self.assertEqual(override.config_dir, default_owned_config_dir(TARGET_ROOT))
        self.assertEqual(override.config_dir, f"{TARGET_ROOT}-config")
        self.assertFalse(override.config_dir.startswith(TARGET_ROOT + "/"))
        self.assertEqual(override.commandline, f'--config "{override.config_dir}"')

    def test_nested_config_dir_is_rejected(self) -> None:
        with self.assertRaises(TargetPathError):
            build_override(
                self.synthetic.profile,
                self._layout(),
                package="com.ast.openmw",
                user_config_dir=f"{TARGET_ROOT}/config",
            )

    def test_custom_app_files_dir_is_configurable(self) -> None:
        override = build_override(
            self.synthetic.profile,
            self._layout(),
            package="com.ast.openmw",
            app_files_dir="/data/user/10/com.ast.openmw/files",
        )
        self.assertIn(
            "/data/user/10/com.ast.openmw/files/launcher-settings",
            override.data_dirs,
        )
        self.assertNotIn(
            "/data/user/0/com.ast.openmw/files/launcher-settings",
            override.data_dirs,
        )

    def test_override_contains_no_save_paths(self) -> None:
        override = build_override(
            self.synthetic.profile,
            self._layout(),
            package="com.ast.openmw",
        )
        combined = " ".join(override.data_dirs + override.content).lower()
        self.assertNotIn("/saves", combined)
        self.assertNotIn(".ess", combined)


class ExplicitOverrideTests(unittest.TestCase):
    def _build(self, **overrides):
        values = dict(
            target_root=TARGET_ROOT,
            layers=["Data Files", "mod-0000", "mod-0001"],
            content=["Morrowind.esm", "Tribunal.esm", "Bloodmoon.esm"],
            fallback_archives=["Morrowind.bsa", "Tribunal.bsa"],
            package="com.ast.openmw",
        )
        values.update(overrides)
        return build_explicit_override(**values)

    def test_exact_layer_order_and_launcher_layer(self) -> None:
        override = self._build()
        self.assertEqual(override.errors, [])
        user_files = default_user_files_dir("com.ast.openmw")
        self.assertEqual(
            override.data_dirs,
            [
                f"{user_files}/resources/vfs-mw",
                f"{TARGET_ROOT}/Data Files",
                f"{TARGET_ROOT}/mod-0000",
                f"{TARGET_ROOT}/mod-0001",
                "/data/user/0/com.ast.openmw/files/handheld",
                "/data/user/0/com.ast.openmw/files/launcher-settings",
                "/data/user/0/com.ast.openmw/files/cheats",
            ],
        )
        self.assertEqual(override.engine_data, [f"{user_files}/resources/vfs-mw"])
        self.assertEqual(override.replace, list(REPLACE_KEYS))
        self.assertEqual(
            override.content,
            [
                "Morrowind.esm",
                "Tribunal.esm",
                "Bloodmoon.esm",
                "handheld.omwscripts",
                "launcher-settings.omwscripts",
                "cheats.omwscripts",
            ],
        )
        self.assertEqual(
            override.commandline,
            f'--config "{TARGET_ROOT}-config"',
        )

    def test_explicit_override_parses_and_validates(self) -> None:
        override = self._build()
        parsed = parse_openmw_text(override.text)
        self.assertIsNone(parsed["error"])
        self.assertEqual(parsed["data_dirs"], override.data_dirs)
        self.assertEqual(parsed["content"], override.content)
        report = validate_override(
            text=override.text,
            expected_data_dirs=override.data_dirs,
            expected_fallback=override.fallback_archives,
            expected_content=override.content,
            expected_groundcover=override.groundcover,
            expected_encoding="win1252",
            expected_replace=override.replace,
            launcher_data_dirs=override.preserved_launcher_data,
            launcher_content=override.preserved_launcher_content,
            engine_data_dirs=override.engine_data,
        )
        self.assertEqual(report.errors, [])

    def test_explicit_override_keeps_existing_script_position(self) -> None:
        override = self._build(
            content=[
                "Morrowind.esm",
                "launcher-settings.omwscripts",
                "handheld.omwscripts",
            ]
        )
        self.assertEqual(
            override.content,
            [
                "Morrowind.esm",
                "launcher-settings.omwscripts",
                "handheld.omwscripts",
                "cheats.omwscripts",
            ],
        )
        self.assertEqual(
            override.preserved_launcher_content,
            [
                "handheld.omwscripts",
                "launcher-settings.omwscripts",
                "cheats.omwscripts",
            ],
        )

    def test_explicit_override_requires_base_game(self) -> None:
        override = self._build(layers=["mod-0000"])
        self.assertTrue(any("Data Files" in error for error in override.errors))

    def test_explicit_override_rejects_unsafe_or_duplicate_layers(self) -> None:
        override = self._build(
            layers=["Data Files", "mod-0000", "../mod-0001", "mod-0000"]
        )
        self.assertTrue(any("traversal" in error for error in override.errors))
        self.assertTrue(any("more than once" in error for error in override.errors))

    def test_explicit_override_rejects_duplicate_content(self) -> None:
        override = self._build(
            content=["Morrowind.esm", "Morrowind.esm"]
        )
        self.assertTrue(any("repeats" in error for error in override.errors))

    def test_explicit_override_has_no_pc_paths(self) -> None:
        override = self._build()
        combined = " ".join(override.data_dirs + override.content)
        self.assertNotIn("C:\\", combined)
        self.assertNotIn("/saves", combined.lower())


if __name__ == "__main__":
    unittest.main()
