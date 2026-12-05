from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from packaging.safepaths import (
    UnsafePath,
    resolve_under,
    validate_target_path,
)


class SafePathTests(unittest.TestCase):
    def test_plain_relative_path(self) -> None:
        self.assertEqual(
            validate_target_path("Textures/Ärmel Set/a.dds"),
            "Textures/Ärmel Set/a.dds",
        )

    def test_backslashes_translate(self) -> None:
        self.assertEqual(validate_target_path("meshes\\m\\a.nif"), "meshes/m/a.nif")

    def test_absolute_rejected(self) -> None:
        for value in ("/data/a.dds", "C:/data/a.dds", "C:\\data\\a.dds"):
            with self.subTest(value=value), self.assertRaises(UnsafePath):
                validate_target_path(value)

    def test_unc_rejected(self) -> None:
        with self.assertRaises(UnsafePath):
            validate_target_path("\\\\server\\share\\a.dds")

    def test_parent_segment_rejected(self) -> None:
        for value in ("../a.dds", "a/../../b.dds", "a/..", ".."):
            with self.subTest(value=value), self.assertRaises(UnsafePath):
                validate_target_path(value)

    def test_dot_and_empty_segments_rejected(self) -> None:
        for value in ("./a.dds", "a//b.dds", "a/", ""):
            with self.subTest(value=value), self.assertRaises(UnsafePath):
                validate_target_path(value)

    def test_control_characters_rejected(self) -> None:
        with self.assertRaises(UnsafePath):
            validate_target_path("a\x00b.dds")
        with self.assertRaises(UnsafePath):
            validate_target_path("a\x1fb.dds")

    def test_reserved_windows_name_rejected(self) -> None:
        for value in ("CON", "con.txt", "LPT1/a.dds", "nul"):
            with self.subTest(value=value), self.assertRaises(UnsafePath):
                validate_target_path(value)

    def test_trailing_space_and_dot_rejected(self) -> None:
        for value in ("a /b.dds", "a./b.dds", "a/b. "):
            with self.subTest(value=value), self.assertRaises(UnsafePath):
                validate_target_path(value)

    def test_windows_invalid_characters_rejected(self) -> None:
        for value in ("a:b.dds", "a?b.dds", "a*b.dds", "a|b.dds", 'a"b.dds'):
            with self.subTest(value=value), self.assertRaises(UnsafePath):
                validate_target_path(value)

    def test_segment_length_limit(self) -> None:
        with self.assertRaises(UnsafePath):
            validate_target_path("a" * 256)
        self.assertEqual(len(validate_target_path("a" * 255)), 255)

    def test_resolve_under_refuses_escape(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "staging"
            root.mkdir()
            self.assertEqual(resolve_under(root, "a/b.dds"), root / "a" / "b.dds")
            with self.assertRaises(UnsafePath):
                resolve_under(root, "../escape.dds")


if __name__ == "__main__":
    unittest.main()
