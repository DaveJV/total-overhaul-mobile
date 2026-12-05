from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mobile_config.override import (
    LAUNCHER_CONTENT_FILES,
    LAUNCHER_DATA_COMPONENTS,
    REPLACE_KEYS,
    build_override,
)
from mobile_config.paths import build_layout
from mobile_config.profile import SourceProfile
from mobile_config.validate import parse_openmw_text, validate_override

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


if __name__ == "__main__":
    unittest.main()
