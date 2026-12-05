from __future__ import annotations

import unittest

from total_overhaul_mobile.textures.headers import DDS_HEADER_BYTES
from total_overhaul_mobile.textures.sizing import (
    chain_bytes,
    full_mip_count,
    project_dimensions,
    projection_for_tier,
    rgba8_chain_bytes,
)

from meta_fixture import make_meta as meta


class MipAndProjectionTests(unittest.TestCase):
    def test_full_mip_count_for_power_and_non_power_sizes(self) -> None:
        self.assertEqual(full_mip_count(1024, 1024), 11)
        self.assertEqual(full_mip_count(2048, 512), 12)
        self.assertEqual(full_mip_count(126, 1024), 11)
        self.assertEqual(full_mip_count(1, 1), 1)

    def test_bc1_1024_full_chain_is_exact(self) -> None:
        payload = chain_bytes(1024, 1024, 11, "BC1")
        self.assertEqual(payload, 699064)
        self.assertEqual(payload + DDS_HEADER_BYTES, 699192)

    def test_bc2_and_bc3_use_16_byte_blocks(self) -> None:
        self.assertEqual(chain_bytes(4, 4, 1, "BC2"), 16)
        self.assertEqual(chain_bytes(4, 4, 1, "BC3"), 16)
        self.assertEqual(chain_bytes(8, 8, 1, "BC3"), 64)

    def test_uncompressed_sizes(self) -> None:
        self.assertEqual(chain_bytes(8, 8, 1, "UNCOMPRESSED_24BIT"), 192)
        self.assertEqual(chain_bytes(8, 8, 1, "UNCOMPRESSED_32BIT"), 256)
        self.assertEqual(chain_bytes(8, 8, 1, "UNCOMPRESSED_16BIT"), 128)

    def test_volume_depth_halves_per_mip(self) -> None:
        self.assertEqual(chain_bytes(8, 8, 3, "BC1", depth=4), 152)
        self.assertEqual(chain_bytes(256, 256, 9, "UNCOMPRESSED_32BIT", depth=32), 9587028)

    def test_projection_clamps_long_side_without_upscale(self) -> None:
        self.assertEqual(project_dimensions(2048, 2048, 1024), (1024, 1024))
        self.assertEqual(project_dimensions(1024, 512, 2048), (1024, 512))
        self.assertEqual(project_dimensions(2048, 16691, 1024), (126, 1024))
        self.assertEqual(project_dimensions(16691, 2048, 2048), (2048, 251))

    def test_projection_preserves_mips_and_caps_at_target_chain(self) -> None:
        projection = projection_for_tier(meta(width=2048, height=2048, mipmaps=12), 1024)
        self.assertEqual((projection.width, projection.height), (1024, 1024))
        self.assertEqual(projection.mipmaps, 11)
        self.assertEqual(projection.storage_bytes, 699192)
        self.assertEqual(projection.runtime_rgba8_bytes, 5592404)
        self.assertTrue(projection.resized)

    def test_single_mip_stays_single_mip(self) -> None:
        projection = projection_for_tier(meta(width=2048, height=2048, mipmaps=1), 1024)
        self.assertEqual(projection.mipmaps, 1)

    def test_runtime_rgba8_volume_matches_by_hand(self) -> None:
        self.assertEqual(rgba8_chain_bytes(8, 8, 3, depth=4), 1168)

    def test_unknown_format_has_no_storage_projection(self) -> None:
        projection = projection_for_tier(meta(format_label="BC7_UNORM", fourcc="DX10", dxgi_format=98), 512)
        self.assertIsNone(projection.storage_bytes)


if __name__ == "__main__":
    unittest.main()
