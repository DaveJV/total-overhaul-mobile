from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.inventory.config import (
    ConfigError,
    iter_config_entries,
    load_profile,
    parse_config_file,
    parse_openmw_cfg,
)


class ConfigParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write(self, name: str, text: str, encoding: str = "utf-8") -> Path:
        path = self.root / name
        path.write_text(text, encoding=encoding)
        return path

    def test_openmw_lists_preserve_order_and_duplicates_accumulate(self) -> None:
        path = self.write(
            "openmw.cfg",
            "\n".join(
                [
                    "# comment header",
                    "no-sound=0",
                    'data="C:\\mods\\A"',
                    "data=C:/mods/B",
                    "fallback-archive=Morrowind.bsa",
                    "fallback-archive=Tribunal.bsa",
                    "content=Morrowind.esm",
                    "content=Other.ESP",
                    "groundcover=grass.esp",
                    "encoding=win1252",
                ]
            ),
        )
        model = parse_openmw_cfg(path)
        self.assertEqual(model.data_dirs, ["C:\\mods\\A", "C:/mods/B"])
        self.assertEqual(model.fallback_archives, ["Morrowind.bsa", "Tribunal.bsa"])
        self.assertEqual(model.content, ["Morrowind.esm", "Other.ESP"])
        self.assertEqual(model.groundcover, ["grass.esp"])
        self.assertEqual(model.encoding, "win1252")
        self.assertEqual([key for key, _ in model.unknown], ["no-sound"])

    def test_comment_only_at_line_start_so_hash_in_value_is_kept(self) -> None:
        path = self.write(
            "openmw.cfg",
            "content=Name # not a comment\n# whole line comment\ncontent=Next.esm\n",
        )
        model = parse_openmw_cfg(path)
        self.assertEqual(model.content, ["Name # not a comment", "Next.esm"])

    def test_quotes_are_stripped_only_at_ends(self) -> None:
        path = self.write(
            "openmw.cfg",
            'data="C:/a b/c"\ndata=C:/trail"\ndata=C:/plain\n',
        )
        model = parse_openmw_cfg(path)
        self.assertEqual(model.data_dirs, ["C:/a b/c", 'C:/trail"', "C:/plain"])

    def test_settings_sections_and_spaced_keys(self) -> None:
        path = self.write(
            "settings.cfg",
            "[General]\ntexture mipmap = linear\n\n[Shadows]\nnumber of shadow maps = 4\n",
        )
        parsed = parse_config_file(path, split_sections=True)
        self.assertEqual(parsed.settings[("General", "texture mipmap")], "linear")
        self.assertEqual(parsed.settings[("Shadows", "number of shadow maps")], "4")

    def test_bom_is_tolerated_and_hashed(self) -> None:
        path = self.root / "openmw.cfg"
        path.write_bytes("\ufeffcontent=A.esm\n".encode("utf-8"))
        parsed = parse_config_file(path, allow_sections=False)
        self.assertEqual(parsed.encoding, "utf-8-sig")
        self.assertEqual(len(parsed.sha256), 64)
        self.assertEqual(parsed.entries, [("content", "A.esm")])

    def test_malformed_line_is_rejected(self) -> None:
        with self.assertRaises(ConfigError):
            list(iter_config_entries("this is not a setting\n"))

    def test_empty_key_is_rejected(self) -> None:
        with self.assertRaises(ConfigError):
            list(iter_config_entries("=value\n"))

    def test_sections_rejected_in_openmw_cfg(self) -> None:
        with self.assertRaises(ConfigError):
            list(iter_config_entries("[General]\n", allow_sections=False))

    def test_load_profile_reads_settings_when_present(self) -> None:
        self.write("openmw.cfg", "data=.\ncontent=A.esm\n")
        self.write("settings.cfg", "[General]\nanisotropy = 16\n")
        model = load_profile(self.root)
        self.assertEqual([file.path.name for file in model.files], ["openmw.cfg", "settings.cfg"])
        self.assertEqual(model.files[1].settings[("General", "anisotropy")], "16")

    def test_base_config_merges_first_and_resolves_tokens(self) -> None:
        install = self.root / "install"
        userdata = self.root / "userdata"
        install.mkdir()
        userdata.mkdir()
        base = install / "openmw.cfg"
        base.write_text(
            "\n".join(
                [
                    'data-local="?userdata?data"',
                    "resources=./resources",
                    "data=./resources/vfs-mw",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        (self.root / "user" / "openmw.cfg").parent.mkdir()
        user = self.root / "user" / "openmw.cfg"
        user.write_text("data=C:/mods/A\ncontent=A.esm\n", encoding="utf-8")

        model = load_profile(self.root / "user", base_config=base, userdata_dir=userdata)
        self.assertEqual(model.data_dirs, [str(install / "resources" / "vfs-mw"), "C:/mods/A"])
        self.assertEqual(model.data_local, str(userdata / "data"))
        self.assertEqual(model.engine_vfs_dir, str(install / "resources" / "vfs"))


if __name__ == "__main__":
    unittest.main()
