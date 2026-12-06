from __future__ import annotations

import os
import struct
import subprocess
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import total_overhaul_mobile.pipeline.atlas as atlas
from pipeline_fixtures import build_bc1

from total_overhaul_mobile.pipeline.atlas import (
    AtlasDependencyError,
    AtlasValidationError,
    Bc1Image,
    EncoderPin,
    atlas_dimensions,
    find_candidates,
    resolve_atlas,
    validate_output,
    verify_encoder,
)
from total_overhaul_mobile.pipeline.util import sha256_file
from total_overhaul_mobile.textures.batch import OutputOverride


def stub_runner(command, cwd):
    output = Path(command[command.index("-o") + 1])
    width = int(command[command.index("-w") + 1])
    height = int(command[command.index("-h") + 1])
    mipmaps = int(command[command.index("-m") + 1])
    (output / "atlas-source.dds").write_bytes(
        build_bc1(width, height, mipmaps=mipmaps)
    )


class AtlasGeometryTests(unittest.TestCase):
    def test_reference_geometry(self) -> None:
        self.assertEqual(atlas_dimensions(2048, 16691, 16384), (2012, 16384))

    def test_long_side_is_limited_and_short_side_is_aligned(self) -> None:
        self.assertEqual(atlas_dimensions(16691, 2048, 16384), (16384, 2012))
        self.assertEqual(atlas_dimensions(100, 200, 16384), (100, 200))

    def test_candidate_requires_a_dimension_above_the_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            within = root / "within.dds"
            within.write_bytes(build_bc1(1024, 1024))
            above = root / "above.dds"
            above.write_bytes(build_bc1(8, 16692))
            rows = [
                {
                    "asset_id": "within",
                    "relative_path": "Textures/within.dds",
                    "source_path": str(within),
                    "is_dds": True,
                    "in_archive": False,
                    "width": 1024,
                    "height": 1024,
                    "mipmaps": 1,
                    "actual_bytes": within.stat().st_size,
                    "format": "BC1",
                },
                {
                    "asset_id": "above",
                    "relative_path": "Textures/above.dds",
                    "source_path": str(above),
                    "is_dds": True,
                    "in_archive": False,
                    "width": 8,
                    "height": 16692,
                    "mipmaps": 1,
                    "actual_bytes": above.stat().st_size,
                    "format": "BC1",
                },
            ]
            candidates = find_candidates(rows)
            self.assertEqual([item.asset_id for item in candidates], ["above"])

    def test_encoder_pin_is_enforced_before_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            encoder = Path(tmp) / "texconv.exe"
            encoder.write_bytes(b"not texconv")
            actual = sha256_file(encoder)
            pin = EncoderPin("texconv", "test", actual)
            identity = verify_encoder(encoder, pin)
            self.assertEqual(identity["sha256"], actual)
            with self.assertRaises(AtlasDependencyError) as caught:
                verify_encoder(encoder, EncoderPin("texconv", "test", "0" * 64))
            self.assertEqual(caught.exception.code, "atlas_encoder_mismatch")
            with self.assertRaises(AtlasDependencyError) as missing:
                verify_encoder(Path(tmp) / "absent.exe", pin)
            self.assertEqual(missing.exception.code, "atlas_encoder_missing")


class AtlasValidationTests(unittest.TestCase):
    def test_rotated_normals_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.dds"
            output = root / "output.dds"
            source.write_bytes(build_bc1(64, 64, solid=(128, 128, 255)))
            output.write_bytes(build_bc1(64, 64, solid=(255, 128, 128)))
            with self.assertRaises(AtlasValidationError) as caught:
                validate_output(
                    source,
                    output,
                    expected_width=64,
                    expected_height=64,
                    expected_mipmaps=1,
                    expected_format="BC1",
                    grid=32,
                )
            self.assertEqual(caught.exception.code, "atlas_validation_failed")

    def test_identical_output_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.dds"
            output = root / "output.dds"
            data = build_bc1(64, 64, solid=(128, 128, 255))
            source.write_bytes(data)
            output.write_bytes(data)
            validation = validate_output(
                source,
                output,
                expected_width=64,
                expected_height=64,
                expected_mipmaps=1,
                expected_format="BC1",
                grid=16,
            )
            self.assertTrue(validation["ok"])
            self.assertLess(validation["p95_angle_deg"], 1.0)

    def test_header_mismatch_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.dds"
            output = root / "output.dds"
            source.write_bytes(build_bc1(64, 64))
            output.write_bytes(build_bc1(32, 32))
            with self.assertRaises(AtlasValidationError) as caught:
                validate_output(
                    source,
                    output,
                    expected_width=64,
                    expected_height=64,
                    expected_mipmaps=1,
                    expected_format="BC1",
                )
            self.assertEqual(caught.exception.code, "atlas_header_mismatch")


class AtlasResolveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "Textures" / "atlas.dds"
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(build_bc1(8, 16692))
        self.encoder = self.root / "texconv.exe"
        self.encoder.write_bytes(b"stub encoder")
        self.pin = EncoderPin("texconv", "stub", sha256_file(self.encoder))
        self.row = {
            "asset_id": "atlas-asset",
            "relative_path": "Textures/atlas.dds",
            "source_path": str(self.source),
            "is_dds": True,
            "in_archive": False,
            "width": 8,
            "height": 16692,
            "mipmaps": 1,
            "actual_bytes": self.source.stat().st_size,
            "format": "BC1",
            "protected": False,
            "semantic_class": "normal",
        }

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_missing_encoder_fails_closed(self) -> None:
        with self.assertRaises(AtlasDependencyError) as caught:
            resolve_atlas(
                [self.row],
                policy="pinned-required",
                encoder_path=None,
                out_dir=self.root / "atlas",
                pin=self.pin,
            )
        self.assertEqual(caught.exception.code, "atlas_encoder_missing")

    def test_stub_encoder_produces_a_loadable_override(self) -> None:
        result = resolve_atlas(
            [self.row],
            policy="pinned-required",
            encoder_path=self.encoder,
            out_dir=self.root / "atlas",
            pin=self.pin,
            runner=stub_runner,
            grid=8,
        )
        self.assertTrue(result.applied)
        self.assertIsNotNone(result.override_path)
        overrides = OutputOverride.load(result.override_path)
        self.assertIn("atlas-asset", overrides)
        document = result.document
        self.assertEqual(document["transform"]["method"], "external_aspect_preserving_resize")
        self.assertTrue(document["transform"]["resampling"])
        self.assertFalse(document["validation"]["byte_identical"])
        self.assertEqual(document["transform"]["output_width"], 8)
        self.assertEqual(document["transform"]["output_height"], 16384)

    def test_override_carries_consumer_decoded_pixel_evidence(self) -> None:
        result = resolve_atlas(
            [self.row],
            policy="pinned-required",
            encoder_path=self.encoder,
            out_dir=self.root / "atlas",
            pin=self.pin,
            runner=stub_runner,
            grid=8,
        )
        validation = result.document["validation"]
        evidence = validation["decoded_pixel_validation"]
        self.assertEqual(evidence["method"], "independent_bc1_normal_map_compare")
        self.assertTrue(evidence["independent_of_encoder"])
        self.assertTrue(evidence["source_decoded"])
        self.assertTrue(evidence["output_decoded"])
        self.assertEqual(evidence["samples"], 64)
        self.assertTrue(evidence["ok"])
        self.assertFalse(evidence["byte_identical"])
        self.assertEqual(evidence["p95_limit_deg"], 12.0)
        # No human visual review is invented; its absence is explicit.
        self.assertEqual(validation["visual_review"]["performed"], False)
        self.assertIn("no human visual review", " ".join(result.limitations))

    def test_override_document_satisfies_the_assembly_evidence_gate(self) -> None:
        from total_overhaul_mobile.packaging.texture_batch import (
            override_evidence_problems,
        )

        result = resolve_atlas(
            [self.row],
            policy="pinned-required",
            encoder_path=self.encoder,
            out_dir=self.root / "atlas",
            pin=self.pin,
            runner=stub_runner,
            grid=8,
        )
        document = result.document
        self.assertEqual(
            override_evidence_problems(
                document["transform"], document["validation"]
            ),
            [],
        )

    def test_reference_identity_requires_the_full_digest(self) -> None:
        result = resolve_atlas(
            [self.row],
            policy="pinned-required",
            encoder_path=self.encoder,
            out_dir=self.root / "atlas",
            pin=self.pin,
            runner=stub_runner,
            grid=8,
        )
        actual = result.document["output_sha256"]
        with mock.patch.object(atlas, "REFERENCE_OUTPUT_SHA256", actual):
            matching = resolve_atlas(
                [self.row],
                policy="pinned-required",
                encoder_path=self.encoder,
                out_dir=self.root / "atlas-full",
                pin=self.pin,
                runner=stub_runner,
                grid=8,
            )
        self.assertTrue(matching.document["validation"]["reference_identical"])

        # A shared 8-hex prefix is not enough for the old weak comparison.
        prefix_only = actual[:8] + ("0" if actual[8] != "0" else "1") + actual[9:]
        self.assertNotEqual(prefix_only, actual)
        with mock.patch.object(atlas, "REFERENCE_OUTPUT_SHA256", prefix_only):
            collided = resolve_atlas(
                [self.row],
                policy="pinned-required",
                encoder_path=self.encoder,
                out_dir=self.root / "atlas-prefix",
                pin=self.pin,
                runner=stub_runner,
                grid=8,
            )
        self.assertFalse(collided.document["validation"]["reference_identical"])
        self.assertEqual(
            collided.document["validation"]["reference_output_sha256"], prefix_only
        )

    def test_non_normal_candidate_is_refused_before_encoding(self) -> None:
        row = dict(self.row, semantic_class="diffuse")
        calls: list[str] = []

        def runner(command, cwd):  # pragma: no cover - must not be called
            calls.append("encoded")

        with self.assertRaises(AtlasDependencyError) as caught:
            resolve_atlas(
                [row],
                policy="pinned-required",
                encoder_path=self.encoder,
                out_dir=self.root / "atlas-diffuse",
                pin=self.pin,
                runner=runner,
            )
        self.assertEqual(caught.exception.code, "atlas_unsupported_semantics")
        self.assertEqual(calls, [])

    def test_two_candidates_are_ambiguous(self) -> None:
        second = self.root / "Textures" / "second.dds"
        second.write_bytes(build_bc1(8, 16692))
        other = dict(self.row, asset_id="second", relative_path="Textures/second.dds", source_path=str(second))
        with self.assertRaises(AtlasDependencyError) as caught:
            resolve_atlas(
                [self.row, other],
                policy="pinned-required",
                encoder_path=self.encoder,
                out_dir=self.root / "atlas",
                pin=self.pin,
                runner=stub_runner,
            )
        self.assertEqual(caught.exception.code, "atlas_candidate_ambiguous")


class EncoderLaunchFlagTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows process launch flags")
    def test_encoder_default_launch_hides_console_and_sets_stdin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            encoder = root / "texconv.exe"
            encoder.write_bytes(b"stub encoder")
            source = root / "source.dds"
            source.write_bytes(build_bc1(4, 4))
            captured: list[dict] = []

            def fake_run(command, **kwargs):
                captured.append(kwargs)
                output = Path(command[command.index("-o") + 1])
                (output / "encoded.dds").write_bytes(build_bc1(4, 4))
                return types.SimpleNamespace(returncode=0, stderr="", stdout="")

            with mock.patch.object(
                atlas.subprocess, "run", side_effect=fake_run
            ) as patched:
                atlas.run_encoder(
                    encoder,
                    source,
                    root / "stage",
                    width=4,
                    height=4,
                    mipmaps=1,
                    format_label="BC1",
                )
            kwargs = patched.call_args.kwargs
            self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
            flags = int(kwargs["creationflags"])
            self.assertTrue(flags & subprocess.CREATE_NEW_PROCESS_GROUP)
            self.assertTrue(flags & subprocess.CREATE_NO_WINDOW)


if __name__ == "__main__":
    unittest.main()
