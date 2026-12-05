from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.inventory.dds import DdsError, is_compressed, parse_dds

DDSD_CAPS = 0x1
DDSD_HEIGHT = 0x2
DDSD_WIDTH = 0x4
DDSD_PIXELFORMAT = 0x1000
DDPF_FOURCC = 0x4
DDPF_RGB = 0x40
DDSCAPS_TEXTURE = 0x1000
DDSCAPS2_CUBEMAP = 0x200


def build_dds(
    *,
    width: int = 256,
    height: int = 128,
    mipmaps: int = 1,
    fourcc: bytes = b"DXT1",
    bit_count: int = 0,
    rgb_masks: tuple[int, int, int, int] = (0, 0, 0, 0),
    caps2: int = 0,
    dxgi_format: int | None = None,
    array_size: int = 1,
    depth: int = 0,
) -> bytes:
    flags = DDSD_CAPS | DDSD_HEIGHT | DDSD_WIDTH | DDSD_PIXELFORMAT
    if dxgi_format is None:
        pf = struct.pack("<II4sIIIII", 32, DDPF_FOURCC if fourcc else DDPF_RGB, fourcc, bit_count, *rgb_masks)
    else:
        pf = struct.pack("<II4sIIIII", 32, DDPF_FOURCC, b"DX10", 0, 0, 0, 0, 0)
    header = struct.pack("<IIIIII", 124, flags, height, width, 0, depth)
    header += struct.pack("<I", mipmaps) + b"\0" * 44
    header += pf
    header += struct.pack("<IIIII", DDSCAPS_TEXTURE, caps2, 0, 0, 0)
    assert len(header) == 124, len(header)
    payload = b"DDS " + header
    if dxgi_format is not None:
        payload += struct.pack("<IIIII", dxgi_format, 3, 0, array_size, 0)
    return payload


class DdsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write(self, payload: bytes, name: str = "a.dds") -> Path:
        path = self.root / name
        path.write_bytes(payload)
        return path

    def test_dxt1_header(self) -> None:
        info = parse_dds(self.write(build_dds(width=1024, height=512, mipmaps=11)))
        self.assertEqual((info.width, info.height), (1024, 512))
        self.assertEqual(info.format_label, "BC1")
        self.assertEqual(info.mipmaps, 11)
        self.assertFalse(info.cubemap)
        self.assertTrue(is_compressed(info.format_label))

    def test_uncompressed_header(self) -> None:
        info = parse_dds(
            self.write(build_dds(fourcc=b"", bit_count=32, rgb_masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000)))
        )
        self.assertEqual(info.format_label, "UNCOMPRESSED_32BIT")
        self.assertFalse(is_compressed(info.format_label))

    def test_dx10_bc7_and_array(self) -> None:
        info = parse_dds(
            self.write(
                build_dds(dxgi_format=98, array_size=4, caps2=DDSCAPS2_CUBEMAP),
                "bc7.dds",
            )
        )
        self.assertEqual(info.format_label, "BC7_UNORM")
        self.assertEqual(info.array_size, 4)
        self.assertTrue(info.cubemap)
        self.assertEqual(info.dxgi_format, 98)

    def test_unknown_dxgi_format_is_labelled(self) -> None:
        info = parse_dds(self.write(build_dds(dxgi_format=1234), "unknown.dds"))
        self.assertEqual(info.format_label, "DXGI_1234")

    def test_bad_magic_raises(self) -> None:
        with self.assertRaises(DdsError):
            parse_dds(self.write(b"NOPE" + b"\0" * 200))

    def test_short_file_raises(self) -> None:
        with self.assertRaises(DdsError):
            parse_dds(self.write(b"DDS " + b"\0" * 10))

    def test_zero_dimension_raises(self) -> None:
        with self.assertRaises(DdsError):
            parse_dds(self.write(build_dds(width=0)))

    def test_dx10_truncated_raises(self) -> None:
        payload = build_dds(dxgi_format=98)
        with self.assertRaises(DdsError):
            parse_dds(self.write(payload[:-8], "trunc.dds"))


if __name__ == "__main__":
    unittest.main()
