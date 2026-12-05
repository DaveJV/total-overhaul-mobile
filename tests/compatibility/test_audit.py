import struct
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.compatibility import (
    ANDIWELI_051_020,
    PC_052,
    assess,
    check_content_paths,
    read_openmw_cfg,
    render_markdown,
    scan_dds,
    scan_lua,
    scan_media,
)
from total_overhaul_mobile.compatibility.audit import ConfigScan, DdsScan, LuaScan, MediaScan
from total_overhaul_mobile.compatibility.model import Status


def write_dds(path: Path, fourcc: bytes, width: int, height: int, raw_bpp: int = 0):
    header = bytearray(128)
    header[0:4] = b"DDS "
    struct.pack_into("<I", header, 4, 124)
    struct.pack_into("<I", header, 12, height)
    struct.pack_into("<I", header, 16, width)
    struct.pack_into("<I", header, 76, 32)
    if fourcc:
        struct.pack_into("<I", header, 80, 0x4)
        header[84:88] = fourcc
    else:
        struct.pack_into("<I", header, 80, 0x40)
        struct.pack_into("<H", header, 88, raw_bpp)
    path.write_bytes(bytes(header))


class ConfigTests(unittest.TestCase):
    def test_reads_quoted_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "openmw.cfg"
            cfg.write_text(
                'data="C:\\Mods\\A"\n'
                'content="Morrowind.esm"\n'
                'groundcover="Grass.esp"\n'
                'fallback="Morrowind.bsa"\n',
                encoding="utf-8",
            )
            scan = read_openmw_cfg(str(cfg))
            self.assertEqual(scan.data_dirs, [r"C:\Mods\A"])
            self.assertEqual(scan.content, ["Morrowind.esm"])
            self.assertEqual(scan.groundcover, ["Grass.esp"])
            self.assertEqual(scan.fallback_archives, ["Morrowind.bsa"])

    def test_content_check_is_case_insensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Morrowind.ESM").write_bytes(b"")
            (root / "grass.esp").write_bytes(b"")
            cfg = ConfigScan(
                data_dirs=[str(root)],
                content=["morrowind.esm", "missing.esp"],
                groundcover=["Grass.ESP"],
            )
            check_content_paths(cfg)
            self.assertEqual(cfg.missing_content, ["missing.esp"])
            self.assertEqual(cfg.missing_groundcover, [])


class LuaTests(unittest.TestCase):
    def test_declared_minimum_is_hard_requirement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "modinfo.lua").write_text(
                "return { minApiVersion = 130 }\n", encoding="utf-8"
            )
            scan = scan_lua(str(root))
            self.assertEqual(scan.required_revision, 130)

    def test_error_after_low_check_is_hard_requirement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "global.lua").write_text(
                "if core.API_REVISION < 131 then\n"
                "  error('too old')\n"
                "end\n",
                encoding="utf-8",
            )
            scan = scan_lua(str(root))
            self.assertEqual(scan.hard_error_threshold, 131)
            self.assertEqual(scan.required_revision, 131)

    def test_high_gate_without_error_is_optional(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "feature.lua").write_text(
                "local hasCursor = core.API_REVISION >= 161\n", encoding="utf-8"
            )
            scan = scan_lua(str(root))
            self.assertEqual(scan.required_revision, 0)
            self.assertIn(161, scan.feature_gates)
            self.assertIn(161, scan.gates_above(129))


class TextureTests(unittest.TestCase):
    def test_classifies_s3tc_and_raw_and_decoded_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_dds(root / "a.dds", b"DXT1", 1024, 512)
            write_dds(root / "b.dds", b"DXT5", 256, 256)
            write_dds(root / "c.dds", b"", 64, 64, raw_bpp=32)
            scan = scan_dds(str(root), ANDIWELI_051_020.texture_formats)
            self.assertEqual(scan.files, 3)
            self.assertEqual(scan.formats["DXT1"], 1)
            self.assertEqual(scan.formats["DXT5"], 1)
            self.assertEqual(scan.formats["RAW32"], 1)
            self.assertEqual(scan.max_dimension, 1024)
            self.assertEqual(scan.decoded_bytes, (1024 * 512 + 256 * 256 + 64 * 64) * 4)
            self.assertEqual(scan.unsupported_formats, {})

    def test_dx10_is_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_dds(root / "bc7.dds", b"DX10", 128, 128)
            scan = scan_dds(str(root), ANDIWELI_051_020.texture_formats)
            self.assertIn("DX10", scan.unsupported_formats)


class MediaTests(unittest.TestCase):
    def test_counts_only_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a.mp3", "b.wav", "c.bik", "d.txt", "e.opus"):
                (root / name).write_bytes(b"")
            scan = scan_media(str(root))
            self.assertEqual(scan.counts, {"mp3": 1, "wav": 1, "bik": 1, "opus": 1})
            self.assertEqual(scan.audio, {"mp3": 1, "wav": 1, "opus": 1})
            self.assertEqual(scan.video, {"bik": 1})


class AssessmentTests(unittest.TestCase):
    def _assess(self, lua=None, dds=None, media=None, config=None, source=None):
        return assess(
            ANDIWELI_051_020,
            lua or LuaScan(),
            dds or DdsScan(),
            media or MediaScan(),
            config or ConfigScan(),
            source_profile=source,
        )

    def test_clean_source_has_no_blockers(self):
        result = self._assess()
        self.assertEqual(result.blockers, [])
        statuses = {c.key: c.status for c in result.capabilities}
        self.assertEqual(statuses["lua_api"], Status.VERIFIED)
        self.assertEqual(statuses["device_runtime"], Status.NEEDS_DEVICE_TEST)

    def test_lua_above_target_blocks(self):
        result = self._assess(lua=LuaScan(declared_minimum=130))
        self.assertTrue(any(f.key == "lua_api" for f in result.blockers))

    def test_unsupported_texture_blocks(self):
        dds = DdsScan(files=1, formats={"DX10": 1}, unsupported_formats={"DX10": 1})
        result = self._assess(dds=dds)
        self.assertTrue(any(f.key == "texture_format" for f in result.blockers))

    def test_oversize_texture_blocks(self):
        dds = DdsScan(files=1, formats={"DXT5": 1}, max_dimension=32768)
        result = self._assess(dds=dds)
        self.assertTrue(any(f.key == "texture_dimension" for f in result.blockers))

    def test_save_downgrade_blocks(self):
        result = self._assess(source=PC_052)
        self.assertTrue(any(f.key == "save_format" for f in result.blockers))

    def test_unsupported_media_blocks(self):
        result = self._assess(media=MediaScan(counts={"mp4": 1}))
        self.assertTrue(any(f.key == "media_codec" for f in result.blockers))

    def test_missing_content_blocks(self):
        config = ConfigScan(content=["missing.esp"], missing_content=["missing.esp"])
        result = self._assess(config=config)
        self.assertTrue(any(f.key == "content_missing" for f in result.blockers))

    def test_report_mentions_blockers_and_matrix(self):
        result = self._assess(lua=LuaScan(declared_minimum=130))
        text = render_markdown(result, context={"Source": "synthetic"})
        self.assertIn("G0.5", text)
        self.assertIn("BLOCKER: lua_api", text)
        self.assertIn("Capability matrix", text)


class ProfileTests(unittest.TestCase):
    def test_android_profile_values(self):
        self.assertEqual(ANDIWELI_051_020.engine_version, "0.51.0")
        self.assertEqual(ANDIWELI_051_020.lua_api_revision, 129)
        self.assertEqual(ANDIWELI_051_020.abi, "arm64-v8a")
        self.assertTrue(ANDIWELI_051_020.supports_video("bink"))
        self.assertTrue(ANDIWELI_051_020.supports_audio("opus"))
        self.assertFalse(ANDIWELI_051_020.supports_texture_format("DX10"))

    def test_pc_profile_is_newer(self):
        self.assertEqual(PC_052.lua_api_revision, 166)
        self.assertGreater(PC_052.lua_api_revision, ANDIWELI_051_020.lua_api_revision)
        self.assertGreater(PC_052.save_format, ANDIWELI_051_020.save_format)


if __name__ == "__main__":
    unittest.main()
