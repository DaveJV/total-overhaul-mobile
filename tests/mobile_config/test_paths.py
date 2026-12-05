from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.mobile_config.paths import (
    TargetPathError,
    build_layout,
    install_root_from_vfs,
    validate_relative_path,
    validate_target_root,
)


class TargetRootTests(unittest.TestCase):
    def test_absolute_posix_root_is_accepted(self) -> None:
        result = validate_target_root(
            "/storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW"
        )
        self.assertEqual(result.warnings, [])

    def test_windows_drive_path_is_rejected(self) -> None:
        for value in ("C:\\OpenMW", "C:/OpenMW", r"\\server\share"):
            with self.subTest(value=value):
                with self.assertRaises(TargetPathError):
                    validate_target_root(value)

    def test_relative_and_traversal_roots_are_rejected(self) -> None:
        for value in ("OpenMW/data", "/storage/../data", "/storage//data", "/"):
            with self.subTest(value=value):
                with self.assertRaises(TargetPathError):
                    validate_target_root(value)

    def test_trailing_separator_is_rejected(self) -> None:
        with self.assertRaises(TargetPathError):
            validate_target_root("/storage/emulated/0/OpenMW/")

    def test_non_ascii_root_warns_but_is_preserved(self) -> None:
        result = validate_target_root("/storage/emulated/0/OpenMW/Données")
        self.assertTrue(result.warnings)
        self.assertIn("non-ASCII", result.warnings[0])


class RelativePathTests(unittest.TestCase):
    def test_safe_relative_path(self) -> None:
        validate_relative_path("data/0000")

    def test_unsafe_components(self) -> None:
        for value in (
            "../x",
            "/abs",
            "a\\b",
            "a/",
            "a/./b",
            "a/../b",
            "a//b",
            "CON",
            "nul.txt",
            "a:b",
            "a?b",
            "a/b. ",
            "a/\x01b",
        ):
            with self.subTest(value=value):
                with self.assertRaises(TargetPathError):
                    validate_relative_path(value)

    def test_non_ascii_relative_path_warns(self) -> None:
        result = validate_relative_path("data/Café")
        self.assertTrue(result.warnings)


class LayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.install = self.root / "install"
        self.engine_vfs = self.install / "resources" / "vfs"
        self.vfs_mw = self.install / "resources" / "vfs-mw"
        self.game = self.root / "game"
        self.mod_a = self.root / "mod_a"
        self.mod_b = self.root / "mod_b"
        for directory in (
            self.engine_vfs,
            self.vfs_mw,
            self.game,
            self.mod_a,
            self.mod_b,
        ):
            directory.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_install_root_from_vfs(self) -> None:
        self.assertEqual(
            Path(install_root_from_vfs(str(self.engine_vfs))), self.install
        )
        self.assertIsNone(install_root_from_vfs(str(self.root / "other")))

    def test_engine_dirs_are_excluded_and_order_is_preserved(self) -> None:
        layout = build_layout(
            [
                str(self.engine_vfs),
                str(self.vfs_mw),
                str(self.game),
                str(self.mod_a),
                str(self.mod_b),
            ],
            target_root="/storage/emulated/0/OpenMW",
            engine_vfs_dir=str(self.engine_vfs),
            base_game_dir=str(self.game),
        )
        self.assertEqual(layout.errors, [])
        self.assertEqual(len(layout.excluded), 2)
        self.assertEqual(
            [Path(mapping.source_path).name for mapping in layout.mappings],
            ["game", "mod_a", "mod_b"],
        )
        self.assertEqual(
            [mapping.target_relative for mapping in layout.mappings],
            ["Data Files", "mod-0000", "mod-0001"],
        )
        self.assertEqual(
            layout.target_dirs()[0], "/storage/emulated/0/OpenMW/Data Files"
        )
        self.assertEqual(layout.base_game_source, str(self.game))

    def test_duplicate_source_dir_is_an_error(self) -> None:
        layout = build_layout(
            [str(self.game), str(self.game) + "/"],
            target_root="/storage/emulated/0/OpenMW",
            engine_vfs_dir=str(self.engine_vfs),
        )
        self.assertTrue(layout.errors)

    def test_custom_prefix(self) -> None:
        layout = build_layout(
            [str(self.game)],
            target_root="/storage/emulated/0/OpenMW",
            engine_vfs_dir=str(self.engine_vfs),
            prefix="pack-",
        )
        self.assertEqual(layout.mappings[0].target_relative, "pack-0000")

    def test_nested_prefix_is_rejected(self) -> None:
        with self.assertRaises(TargetPathError):
            build_layout(
                [str(self.game)],
                target_root="/storage/emulated/0/OpenMW",
                prefix="data/",
            )


if __name__ == "__main__":
    unittest.main()
