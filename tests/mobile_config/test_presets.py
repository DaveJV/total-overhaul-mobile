from __future__ import annotations

import unittest

from total_overhaul_mobile.mobile_config.presets import (
    BALANCED,
    BATTERY,
    PRESETS,
    QUALITY,
    check_progression,
    resolve_preset,
    validate_preset,
)
from total_overhaul_mobile.mobile_config.settings import OWNER_LAUNCHER_SETTINGS, SPEC_BY_KEY


class PresetDefinitionTests(unittest.TestCase):
    def test_all_presets_validate(self) -> None:
        for preset in PRESETS.values():
            with self.subTest(preset=preset.key):
                self.assertEqual(validate_preset(preset), [])

    def test_progression_is_monotonic(self) -> None:
        self.assertEqual(check_progression([BATTERY, BALANCED, QUALITY]), [])

    def test_no_unknown_keys(self) -> None:
        for preset in PRESETS.values():
            unknown = [path for path in preset.settings if path not in SPEC_BY_KEY]
            self.assertEqual(unknown, [], preset.key)

    def test_no_pc_post_processing_chain(self) -> None:
        for preset in PRESETS.values():
            self.assertNotIn("ssao_hq", preset.to_dict()["settings"].get(
                "Post Processing/chain", ""
            ))

    def test_ceiling_policy(self) -> None:
        for preset in PRESETS.values():
            self.assertLessEqual(int(preset.settings[("Shaders", "max lights")]), 8)
            self.assertLessEqual(int(preset.settings[("Video", "framerate limit")]), 60)
            self.assertLessEqual(
                int(preset.settings[("Navigator", "max navmeshdb file size")]), 1024**3
            )


class ResolutionTests(unittest.TestCase):
    def test_balanced_omits_launcher_written_keys(self) -> None:
        resolution = resolve_preset(BALANCED, include_defaults_overrides=True)
        self.assertEqual(resolution.errors, [])
        for path in resolution.settings:
            spec = SPEC_BY_KEY[path]
            self.assertIn(spec.owner, ("config", "launcher_defaults"))
        emitted = set(resolution.settings)
        self.assertNotIn(("Groundcover", "enabled"), emitted)
        self.assertNotIn(("Video", "resolution x"), emitted)
        self.assertNotIn(("Post Processing", "chain"), emitted)
        self.assertNotIn(("Shadows", "enable shadows"), emitted)

    def test_conflicts_report_launcher_ownership(self) -> None:
        resolution = resolve_preset(BALANCED, include_defaults_overrides=True)
        by_key = {(item["section"], item["key"]): item for item in resolution.conflicts}
        self.assertIn(("Groundcover", "density"), by_key)
        self.assertFalse(by_key[("Groundcover", "density")]["applied_in_settings"])
        self.assertIn(("Camera", "viewing distance"), by_key)
        self.assertTrue(by_key[("Camera", "viewing distance")]["applied_in_settings"])

    def test_defaults_overrides_can_be_disabled(self) -> None:
        resolution = resolve_preset(BALANCED, include_defaults_overrides=False)
        self.assertNotIn(("Camera", "viewing distance"), resolution.settings)
        self.assertNotIn(("Video", "framerate limit"), resolution.settings)
        by_key = {(item["section"], item["key"]): item for item in resolution.conflicts}
        self.assertFalse(by_key[("Camera", "viewing distance")]["applied_in_settings"])

    def test_launcher_recommendations_are_present(self) -> None:
        resolution = resolve_preset(BATTERY, include_defaults_overrides=True)
        prefs = resolution.launcher_recommendations
        self.assertEqual(prefs["pref_customResolution"], "")
        self.assertEqual(prefs["gs_enable_shadows"], "false")
        self.assertEqual(prefs["gs_groundcover_density"], "0.50")
        self.assertEqual(prefs["pref_handheld_mode"], "false")
        self.assertEqual(prefs["pref_shadersDir_v2"], "none")
        self.assertEqual(prefs["pref_textureShrinking_v2"], "high")

    def test_libgl_shrink_is_preset_specific(self) -> None:
        expected = {"battery": "high", "balanced": "medium", "quality": "low"}
        for key, value in expected.items():
            with self.subTest(preset=key):
                resolution = resolve_preset(PRESETS[key])
                self.assertEqual(
                    resolution.launcher_recommendations["pref_textureShrinking_v2"],
                    value,
                )

    def test_battery_is_stricter_than_quality(self) -> None:
        battery = resolve_preset(BATTERY, include_defaults_overrides=True)
        quality = resolve_preset(QUALITY, include_defaults_overrides=True)
        self.assertLess(
            float(battery.settings[("Camera", "viewing distance")]),
            float(quality.settings[("Camera", "viewing distance")]),
        )
        self.assertLessEqual(
            int(battery.settings[("Shaders", "max lights")]),
            int(quality.settings[("Shaders", "max lights")]),
        )
        self.assertLessEqual(
            int(battery.launcher_recommendations["gs_framerate_limit"]),
            int(quality.launcher_recommendations["gs_framerate_limit"]),
        )


if __name__ == "__main__":
    unittest.main()
