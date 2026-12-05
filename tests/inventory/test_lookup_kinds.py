from __future__ import annotations

import unittest

from total_overhaul_mobile.inventory.kinds import classify_extension, split_extension
from total_overhaul_mobile.inventory.lookup import (
    ascii_lower_char,
    normalize_lookup_key,
    target_fold_key,
)


class LookupTests(unittest.TestCase):
    def test_ascii_only_lowercase(self) -> None:
        self.assertEqual(ascii_lower_char("A"), "a")
        self.assertEqual(ascii_lower_char("Z"), "z")
        self.assertEqual(ascii_lower_char("Ä"), "Ä")
        self.assertEqual(ascii_lower_char("é"), "é")

    def test_backslash_translation_and_collapse(self) -> None:
        self.assertEqual(
            normalize_lookup_key("Textures\\\\Shared\\\\A.DDS"),
            "textures/shared/a.dds",
        )

    def test_duplicate_and_leading_separators(self) -> None:
        self.assertEqual(normalize_lookup_key("//Meshes//A.NIF"), "meshes/a.nif")
        self.assertEqual(normalize_lookup_key("/"), "")

    def test_unicode_is_not_case_folded(self) -> None:
        self.assertEqual(normalize_lookup_key("Textures/Ä.DDS"), "textures/Ä.dds")
        self.assertNotEqual(
            normalize_lookup_key("Textures/Ä.DDS"),
            normalize_lookup_key("Textures/ä.dds"),
        )

    def test_dot_segments_are_preserved(self) -> None:
        # The engine does not resolve . or .. inside the VFS index.
        self.assertEqual(normalize_lookup_key("a/./b/../c"), "a/./b/../c")

    def test_target_key_does_not_fold_case(self) -> None:
        self.assertEqual(target_fold_key("Textures\\A.dds"), "Textures/A.dds")
        self.assertNotEqual(target_fold_key("A.dds"), target_fold_key("a.dds"))


class KindTests(unittest.TestCase):
    def test_extensions(self) -> None:
        cases = {
            "a.dds": "texture",
            "a.DDS": "texture",
            "a.nif": "mesh",
            "a.kf": "animation",
            "a.mp3": "sound",
            "a.bik": "video",
            "a.omwaddon": "plugin",
            "a.OMWSCRIPTS": "plugin",
            "a.bsa": "archive",
            "a.lua": "script",
            "a.omwfx": "shader",
            "a.ttf": "font",
            "a.layout": "ui",
            "a.toml": "config",
            "README": "other",
        }
        for name, kind in cases.items():
            self.assertEqual(classify_extension(name), kind, name)

    def test_leading_dot_is_not_an_extension(self) -> None:
        self.assertEqual(split_extension(".hidden"), "")
        self.assertEqual(classify_extension(".hidden"), "other")

    def test_last_dot_wins(self) -> None:
        self.assertEqual(split_extension("a.tar.gz"), ".gz")
        self.assertEqual(split_extension("dir.with.dots/file"), "")

    def test_directory_dot_is_ignored(self) -> None:
        self.assertEqual(split_extension("Textures.V2/file"), "")


if __name__ == "__main__":
    unittest.main()
