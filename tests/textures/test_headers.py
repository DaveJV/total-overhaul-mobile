from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.textures.headers import DDS_DX10_HEADER_BYTES, DDS_HEADER_BYTES, read_texture_meta

from dds_fixture import build_dds


class HeaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write(self, name: str, **kwargs):
        path = self.root / name
        path.write_bytes(build_dds(**kwargs))
        return path

    def test_alpha_mask_and_pixel_flags(self) -> None:
        path = self.write(
            "rgba.dds",
            width=8,
            height=8,
            fourcc=b"",
            bit_count=32,
            rgb_masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000),
        )
        meta = read_texture_meta(path)
        self.assertTrue(meta.alpha_pixels)
        self.assertTrue(meta.alpha_capable)
        self.assertEqual(meta.format_label, "UNCOMPRESSED_32BIT")
        self.assertEqual(meta.header_bytes, DDS_HEADER_BYTES)

    def test_rgb_only_is_not_alpha_pixels(self) -> None:
        path = self.write(
            "rgb.dds",
            width=8,
            height=8,
            fourcc=b"",
            bit_count=24,
            rgb_masks=(0xFF0000, 0xFF00, 0xFF, 0),
        )
        meta = read_texture_meta(path)
        self.assertFalse(meta.alpha_pixels)
        self.assertFalse(meta.alpha_capable)

    def test_bc3_alpha_capability_without_alpha_mask(self) -> None:
        meta = read_texture_meta(self.write("dxt5.dds", fourcc=b"DXT5"))
        self.assertFalse(meta.alpha_pixels)
        self.assertTrue(meta.alpha_capable)

    def test_volume_requires_depth_but_records_cap(self) -> None:
        real = read_texture_meta(self.write("volume.dds", depth=4, caps2=0x200000, width=8, height=8))
        self.assertTrue(real.volume)
        self.assertTrue(real.volume_cap)
        misleading = read_texture_meta(self.write("flat.dds", depth=1, caps2=0x200000, width=8, height=8))
        self.assertFalse(misleading.volume)
        self.assertTrue(misleading.volume_cap)

    def test_dx10_header_size(self) -> None:
        meta = read_texture_meta(self.write("bc7.dds", dxgi_format=98))
        self.assertEqual(meta.header_bytes, DDS_DX10_HEADER_BYTES)
        self.assertEqual(meta.format_label, "BC7_UNORM")


if __name__ == "__main__":
    unittest.main()
