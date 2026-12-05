from __future__ import annotations

import unittest

from total_overhaul_mobile.textures.semantics import (
    DEFAULT_CONFIG,
    POLICY_CONDITIONAL,
    POLICY_PROJECT,
    POLICY_PROTECT,
    SemanticConfig,
    classify_semantic,
    policy_for,
    protection_reasons,
)

from meta_fixture import make_meta


class SemanticClassificationTests(unittest.TestCase):
    def test_suffix_classes(self) -> None:
        cases = {
            "textures/rock_01_n.dds": "normal",
            "textures/rock_nh.dds": "normal",
            "textures/rock_normal.dds": "normal",
            "textures/rock_nm.dds": "normal",
            "textures/rock_spec.dds": "specular",
            "textures/rock_s.dds": "specular",
            "textures/rock_height.dds": "height",
            "textures/rock_bump.dds": "height",
            "textures/rock_g.dds": "glow",
            "textures/rock_glow.dds": "glow",
            "textures/rock_mask.dds": "alpha",
            "textures/rock_alpha.dds": "alpha",
            "textures/rock_env.dds": "environment",
            "textures/rock_cube.dds": "environment",
            "textures/rock_lut.dds": "lookup",
            "textures/rock_palette.dds": "lookup",
            "textures/rock_detail.dds": "detail",
            "textures/rock_ao.dds": "material",
            "textures/tx_rock_01.dds": "diffuse",
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(classify_semantic(path, make_meta()), expected)

    def test_ui_lookup_and_support_paths_are_protected_classes(self) -> None:
        cases = {
            "Icons/a/ka_boots.dds": "ui",
            "textures/menu_button.dds": "ui",
            "textures/menu/main/background.dds": "ui",
            "bookart/BookArt.dds": "ui",
            "hudm_textures/hud.dds": "ui",
            "screenshots/shot.dds": "support",
            "docs/example.dds": "support",
            "textures/rock_lut.dds": "lookup",
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(classify_semantic(path, make_meta()), expected)
                self.assertEqual(policy_for(expected), POLICY_PROTECT)

    def test_special_formats_override_semantics(self) -> None:
        self.assertEqual(
            classify_semantic("textures/rock_n.dds", make_meta(volume=True, depth=8)),
            "special",
        )
        self.assertEqual(
            classify_semantic("textures/rock_n.dds", make_meta(cubemap=True)),
            "special",
        )
        self.assertEqual(
            classify_semantic(
                "textures/rock_n.dds",
                make_meta(format_label="BC7_UNORM", fourcc="DX10", dxgi_format=98),
            ),
            "special",
        )

    def test_policy_mapping(self) -> None:
        self.assertEqual(policy_for("diffuse"), POLICY_PROJECT)
        self.assertEqual(policy_for("normal"), POLICY_CONDITIONAL)
        self.assertEqual(policy_for("specular"), POLICY_CONDITIONAL)
        self.assertEqual(policy_for("ui"), POLICY_PROTECT)
        self.assertEqual(policy_for("unknown-class"), POLICY_PROTECT)

    def test_protection_reasons(self) -> None:
        normal = make_meta()
        self.assertEqual(
            protection_reasons("textures/rock_n.dds", normal, "normal", is_dds=True),
            [],
        )
        self.assertEqual(
            protection_reasons("Icons/a/ka_boots.dds", make_meta(), "ui", is_dds=True),
            ["protected_class:ui"],
        )
        volume = make_meta(volume=True, depth=4)
        self.assertIn(
            "volume_texture",
            protection_reasons("shaders/water_nrm.dds", volume, "special", is_dds=True),
        )
        self.assertIn(
            "non_dds_texture",
            protection_reasons("textures/rock_n.png", None, "diffuse", is_dds=False),
        )

    def test_configurable_suffixes(self) -> None:
        config = SemanticConfig(normal_suffixes=("norm",))
        self.assertEqual(
            classify_semantic("textures/rock_n.dds", make_meta(), config),
            "diffuse",
        )
        self.assertEqual(
            classify_semantic("textures/rock_norm.dds", make_meta(), config),
            "normal",
        )
        payload = config.to_dict()
        self.assertEqual(payload["normal_suffixes"], ["norm"])
        round_trip = SemanticConfig.from_mapping(payload)
        self.assertEqual(round_trip, config)

    def test_default_config_does_not_have_unknown_keys(self) -> None:
        self.assertEqual(SemanticConfig.from_mapping(DEFAULT_CONFIG.to_dict()), DEFAULT_CONFIG)


if __name__ == "__main__":
    unittest.main()
