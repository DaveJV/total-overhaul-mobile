from __future__ import annotations

import hashlib
import struct
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.textures.strip import StripError, analyze_top_mip_strip, strip_top_mips

from dds_fixture import build_dds, payload_size


def pattern(length: int, seed: int = 1) -> bytes:
    return bytes(((index * 37 + seed) & 0xFF) for index in range(length))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def header_words(path: Path) -> dict:
    blob = path.read_bytes()[:128]
    header = blob[4:]
    flags = struct.unpack_from("<I", header, 4)[0]
    height = struct.unpack_from("<I", header, 8)[0]
    width = struct.unpack_from("<I", header, 12)[0]
    pitch = struct.unpack_from("<I", header, 16)[0]
    mipmaps = struct.unpack_from("<I", header, 24)[0]
    caps = struct.unpack_from("<I", header, 104)[0]
    return {
        "flags": flags,
        "height": height,
        "width": width,
        "pitch": pitch,
        "mipmaps": mipmaps,
        "caps": caps,
    }


class TopMipStripTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.staging = self.root / "private-staging"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def write(self, name: str, **kwargs) -> Path:
        path = self.root / "source" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(build_dds(**kwargs))
        return path

    def payload(self, width: int, height: int, mipmaps: int, fourcc: bytes, **kwargs) -> bytes:
        return pattern(payload_size(width, height, mipmaps, fourcc, **kwargs))

    def transform(self, source: Path, tier: int = 1024):
        plan = analyze_top_mip_strip(source, tier)
        self.assertTrue(plan.eligible, plan.reason)
        destination = self.staging / source.name
        source_before = source.read_bytes()
        checks = strip_top_mips(source, destination, plan)
        self.assertEqual(source.read_bytes(), source_before)
        return plan, destination, checks

    def test_bc1_strip_geometry_and_payload_bytes(self) -> None:
        data = self.payload(2048, 2048, 12, b"DXT1", bit_count=0)
        source = self.write("bc1.dds", width=2048, height=2048, mipmaps=12, fourcc=b"DXT1", payload_override=data)
        plan, destination, checks = self.transform(source)

        self.assertEqual((plan.output_width, plan.output_height), (1024, 1024))
        self.assertEqual(plan.output_mipmaps, 11)
        self.assertEqual(plan.dropped_levels, 1)
        self.assertEqual(plan.output_bytes, 699192)
        self.assertEqual(destination.stat().st_size, 699192)
        self.assertEqual(checks["source_bytes"], 128 + len(data))
        self.assertTrue(checks["payload_preserved"])
        self.assertTrue(checks["source_unchanged"])
        self.assertTrue(checks["header_matches_plan"])
        self.assertTrue(checks["output_size_matches_plan"])

        output_payload = destination.read_bytes()[128:]
        self.assertEqual(output_payload, data[plan.payload_offset - 128 :])
        self.assertEqual(sha(output_payload), checks["output_payload_sha256"])

        words = header_words(destination)
        self.assertEqual(words["width"], 1024)
        self.assertEqual(words["height"], 1024)
        self.assertEqual(words["mipmaps"], 11)
        self.assertEqual(words["pitch"], 524288)
        self.assertTrue(words["flags"] & 0x20000)

    def test_bc3_and_bc2_alpha_payload_is_identical(self) -> None:
        for fourcc, label in ((b"DXT5", "BC3"), (b"DXT3", "BC2")):
            with self.subTest(fourcc=fourcc):
                data = self.payload(2048, 1024, 12, fourcc)
                source = self.write(
                    f"{label}.dds",
                    width=2048,
                    height=1024,
                    mipmaps=12,
                    fourcc=fourcc,
                    payload_override=data,
                )
                plan, destination, checks = self.transform(source)
                self.assertEqual(plan.format_label, label)
                self.assertTrue(plan.alpha_capable)
                self.assertEqual((plan.output_width, plan.output_height), (1024, 512))
                self.assertTrue(checks["payload_preserved"])
                self.assertEqual(
                    destination.read_bytes()[128:],
                    data[plan.payload_offset - 128 :],
                )

    def test_raw_32bit_payload_is_identical(self) -> None:
        data = self.payload(2048, 2048, 12, b"", bit_count=32)
        source = self.write(
            "raw32.dds",
            width=2048,
            height=2048,
            mipmaps=12,
            fourcc=b"",
            bit_count=32,
            rgb_masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000),
            payload_override=data,
        )
        plan, destination, checks = self.transform(source)
        self.assertEqual(plan.family, "raw")
        self.assertEqual(plan.format_label, "UNCOMPRESSED_32BIT")
        self.assertTrue(plan.alpha_capable)
        self.assertEqual(plan.output_bytes, 5592532)
        self.assertTrue(checks["payload_preserved"])
        self.assertEqual(destination.read_bytes()[128:], data[plan.payload_offset - 128 :])

    def test_dx10_bc1_keeps_the_20_byte_dx10_header(self) -> None:
        data = self.payload(2048, 2048, 12, b"", dxgi_format=71)
        source = self.write(
            "dx10.dds",
            width=2048,
            height=2048,
            mipmaps=12,
            dxgi_format=71,
            payload_override=data,
        )
        plan, destination, checks = self.transform(source)
        self.assertEqual(plan.header_bytes, 148)
        self.assertEqual(destination.stat().st_size, 699212)
        self.assertEqual(destination.read_bytes()[128:148], build_dds(
            width=2048, height=2048, mipmaps=12, dxgi_format=71, payload=False
        )[128:148])
        self.assertTrue(checks["payload_preserved"])

    def test_odd_dimensions_use_the_next_existing_mip_without_resampling(self) -> None:
        data = self.payload(2048, 1500, 12, b"DXT1")
        source = self.write(
            "odd.dds",
            width=2048,
            height=1500,
            mipmaps=12,
            fourcc=b"DXT1",
            payload_override=data,
        )
        plan, destination, checks = self.transform(source)
        self.assertEqual((plan.output_width, plan.output_height), (1024, 750))
        self.assertEqual(plan.output_mipmaps, 11)
        self.assertEqual(destination.read_bytes()[128:], data[plan.payload_offset - 128 :])
        self.assertTrue(checks["payload_preserved"])

    def test_non_power_of_two_can_undershoot_the_tier(self) -> None:
        data = self.payload(1032, 1032, 11, b"DXT1")
        source = self.write(
            "undershoot.dds",
            width=1032,
            height=1032,
            mipmaps=11,
            fourcc=b"DXT1",
            payload_override=data,
        )
        plan, _, _ = self.transform(source)
        self.assertEqual((plan.output_width, plan.output_height), (516, 516))
        self.assertEqual(plan.output_mipmaps, 10)

    def test_single_mip_oversized_is_refused(self) -> None:
        source = self.write("nomip.dds", width=2048, height=2048, mipmaps=1, fourcc=b"DXT1")
        plan = analyze_top_mip_strip(source, 1024)
        self.assertFalse(plan.eligible)
        self.assertEqual(plan.reason, "no_mipmaps")
        with self.assertRaises(StripError):
            strip_top_mips(source, self.staging / "nomip.dds", plan)

    def test_insufficient_mips_are_refused(self) -> None:
        source = self.write("fewmips.dds", width=4096, height=4096, mipmaps=2, fourcc=b"DXT1")
        plan = analyze_top_mip_strip(source, 1024)
        self.assertFalse(plan.eligible)
        self.assertEqual(plan.reason, "insufficient_mipmaps")

    def test_truncated_and_extra_payload_are_refused(self) -> None:
        truncated = self.write(
            "truncated.dds", width=2048, height=2048, mipmaps=12, fourcc=b"DXT1", truncate_payload=7
        )
        extra = self.write(
            "extra.dds", width=2048, height=2048, mipmaps=12, fourcc=b"DXT1", extra_payload=7
        )
        self.assertEqual(analyze_top_mip_strip(truncated, 1024).reason, "payload_geometry_mismatch")
        self.assertEqual(analyze_top_mip_strip(extra, 1024).reason, "payload_geometry_mismatch")

    def test_malformed_headers_are_refused_without_crashing(self) -> None:
        cases = {
            "bad_magic": b"XXXX" + build_dds(width=8, height=8)[4:],
            "short": b"DDS ",
            "zero_width": build_dds(width=8, height=8).replace(
                struct.pack("<I", 8), struct.pack("<I", 0), 1
            ),
        }
        for reason, data in cases.items():
            with self.subTest(reason=reason):
                path = self.root / f"{reason}.dds"
                path.write_bytes(data)
                plan = analyze_top_mip_strip(path, 1024)
                self.assertFalse(plan.eligible)
                self.assertIn(plan.reason, {"bad_magic", "too_small", "zero_dimension"})

    def test_bad_header_size_and_pixel_format_are_refused(self) -> None:
        bad_size = self.root / "badsize.dds"
        blob = bytearray(build_dds(width=8, height=8))
        struct.pack_into("<I", blob, 4, 100)
        bad_size.write_bytes(blob)
        self.assertEqual(analyze_top_mip_strip(bad_size, 1024).reason, "bad_header_size")

        bad_pf = self.root / "badpf.dds"
        blob = bytearray(build_dds(width=8, height=8))
        struct.pack_into("<I", blob, 76, 16)
        bad_pf.write_bytes(blob)
        self.assertEqual(analyze_top_mip_strip(bad_pf, 1024).reason, "bad_pixel_format")

    def test_invalid_mip_flags_are_refused(self) -> None:
        source = self.write(
            "badflags.dds",
            width=2048,
            height=2048,
            mipmaps=12,
            fourcc=b"DXT1",
            flags_override=0x1007,
        )
        plan = analyze_top_mip_strip(source, 1024)
        self.assertEqual(plan.reason, "invalid_flags")
        self.assertIn("DDSD_MIPMAPCOUNT", plan.detail)

    def test_volume_cubemap_array_and_unknown_formats_are_refused(self) -> None:
        volume = self.write(
            "volume.dds", width=256, height=256, mipmaps=9, depth=32, caps2=0x200000
        )
        self.assertEqual(analyze_top_mip_strip(volume, 1024).reason, "unsupported_container")

        cubemap = self.write("cube.dds", width=256, height=256, mipmaps=9, caps2=0x200)
        self.assertEqual(analyze_top_mip_strip(cubemap, 1024).reason, "unsupported_container")

        bc7 = self.write("bc7.dds", width=2048, height=2048, mipmaps=12, dxgi_format=98)
        self.assertEqual(analyze_top_mip_strip(bc7, 1024).reason, "unsupported_format")

        raw12 = self.write(
            "raw12.dds",
            width=1024,
            height=1024,
            mipmaps=1,
            fourcc=b"",
            bit_count=12,
            rgb_masks=(0xFF0000, 0xFF00, 0xFF, 0),
        )
        self.assertEqual(analyze_top_mip_strip(raw12, 512).reason, "unsupported_bit_count")

    def test_already_within_tier_and_anomalous_aspect(self) -> None:
        within = self.write("within.dds", width=1024, height=1024, mipmaps=11, fourcc=b"DXT1")
        self.assertEqual(analyze_top_mip_strip(within, 1024).reason, "already_within_tier")

        atlas = self.write("atlas.dds", width=2048, height=64, mipmaps=1, fourcc=b"DXT1")
        plan = analyze_top_mip_strip(atlas, 1024)
        self.assertEqual(plan.reason, "anomalous_aspect")
        self.assertGreater(plan.aspect_ratio or 0, 8)

    def test_output_clears_mip_flags_when_only_one_level_survives(self) -> None:
        source = self.write("three.dds", width=2048, height=2048, mipmaps=2, fourcc=b"DXT1")
        plan, destination, _ = self.transform(source)
        self.assertEqual(plan.output_mipmaps, 1)
        words = header_words(destination)
        self.assertEqual(words["mipmaps"], 1)
        self.assertFalse(words["flags"] & 0x20000)
        self.assertFalse(words["caps"] & 0x400000)
        self.assertFalse(words["caps"] & 0x8)
        self.assertTrue(words["caps"] & 0x1000)

    def test_destination_inside_source_directory_is_refused(self) -> None:
        source = self.write("safe.dds", width=2048, height=2048, mipmaps=12, fourcc=b"DXT1")
        plan = analyze_top_mip_strip(source, 1024)
        with self.assertRaises(StripError):
            strip_top_mips(source, source.parent / "copy.dds", plan)
        self.assertFalse((source.parent / "copy.dds").exists())

    def test_source_hash_is_checked_before_and_after(self) -> None:
        source = self.write("hash.dds", width=2048, height=2048, mipmaps=12, fourcc=b"DXT1")
        original = source.read_bytes()
        plan, destination, checks = self.transform(source)
        self.assertEqual(checks["source_sha256_before"], checks["source_sha256_after"])
        self.assertTrue(checks["source_unchanged"])
        self.assertNotEqual(sha(original), checks["output_sha256"])
        self.assertGreater(destination.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
