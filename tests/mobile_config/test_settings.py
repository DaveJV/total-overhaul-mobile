from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.mobile_config.settings import (
    BASELINE,
    OWNER_CONFIG,
    OWNER_LAUNCHER_DEFAULTS,
    OWNER_LAUNCHER_SETTINGS,
    SPEC_BY_KEY,
    SettingsError,
    check_no_pc_leak,
    diff_source_settings,
    parse_settings_text,
    read_settings_file,
    render_settings,
    validate_settings,
)


class RegistryTests(unittest.TestCase):
    def test_registry_keys_are_unique(self) -> None:
        self.assertEqual(len(SPEC_BY_KEY), len(BASELINE))

    def test_required_performance_keys_exist(self) -> None:
        for path in (
            ("Camera", "viewing distance"),
            ("Cells", "preload cell cache max"),
            ("Shaders", "max lights"),
            ("Navigator", "max navmeshdb file size"),
            ("Groundcover", "rendering distance"),
            ("Video", "resolution x"),
        ):
            self.assertIn(path, SPEC_BY_KEY)

    def test_owner_classes_are_known(self) -> None:
        owners = {spec.owner for spec in BASELINE}
        self.assertEqual(
            owners,
            {
                OWNER_CONFIG,
                OWNER_LAUNCHER_DEFAULTS,
                OWNER_LAUNCHER_SETTINGS,
            },
        )

    def test_launcher_owned_keys_are_marked(self) -> None:
        self.assertEqual(
            SPEC_BY_KEY[("Video", "resolution x")].owner, OWNER_LAUNCHER_SETTINGS
        )
        self.assertEqual(
            SPEC_BY_KEY[("Groundcover", "enabled")].owner, OWNER_LAUNCHER_SETTINGS
        )
        self.assertEqual(
            SPEC_BY_KEY[("Camera", "viewing distance")].owner,
            OWNER_LAUNCHER_DEFAULTS,
        )


class ValueValidationTests(unittest.TestCase):
    def test_bool(self) -> None:
        spec = SPEC_BY_KEY[("Camera", "small feature culling")]
        self.assertEqual(spec.validate("TRUE"), "true")
        self.assertEqual(spec.validate(False), "false")
        with self.assertRaises(SettingsError):
            spec.validate("yes")

    def test_int_range(self) -> None:
        spec = SPEC_BY_KEY[("Shaders", "max lights")]
        self.assertEqual(spec.validate("6"), "6")
        with self.assertRaises(SettingsError):
            spec.validate(65)
        with self.assertRaises(SettingsError):
            spec.validate(1.5)

    def test_float_range(self) -> None:
        spec = SPEC_BY_KEY[("Camera", "viewing distance")]
        self.assertEqual(spec.validate("4096.0"), "4096.0")
        with self.assertRaises(SettingsError):
            spec.validate(0)
        with self.assertRaises(SettingsError):
            spec.validate("nan")

    def test_enum(self) -> None:
        spec = SPEC_BY_KEY[("General", "texture mipmap")]
        self.assertEqual(spec.validate("LINEAR"), "linear")
        with self.assertRaises(SettingsError):
            spec.validate("trilinear")

    def test_unknown_key_rejected(self) -> None:
        with self.assertRaises(SettingsError):
            validate_settings({("General", "not a real key"): "1"})


class RenderTests(unittest.TestCase):
    def test_render_parse_round_trip(self) -> None:
        values = {
            ("Camera", "viewing distance"): "4096.0",
            ("Shaders", "max lights"): "6",
            ("Groundcover", "stomp intensity"): "1",
            ("Lua", "lua num threads"): "1",
        }
        text = render_settings(values, header=["test header"])
        parsed, duplicates = parse_settings_text(text)
        self.assertEqual(parsed, values)
        self.assertEqual(duplicates, [])
        self.assertIn("[Camera]", text)
        self.assertIn("viewing distance = 4096.0", text)
        self.assertTrue(text.startswith("# test header"))

    def test_duplicate_detection(self) -> None:
        text = "[Camera]\nviewing distance = 1\nviewing distance = 2\n"
        parsed, duplicates = parse_settings_text(text)
        self.assertEqual(parsed[("Camera", "viewing distance")], "2")
        self.assertEqual(duplicates, [("Camera", "viewing distance")])

    def test_read_file(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "settings.cfg"
        path.write_text("[Shaders]\nmax lights = 4\n", encoding="utf-8")
        values, duplicates = read_settings_file(path)
        self.assertEqual(values[("Shaders", "max lights")], "4")
        self.assertEqual(duplicates, [])


class PcLeakTests(unittest.TestCase):
    def test_pc_chain_and_navmesh_are_rejected(self) -> None:
        errors = check_no_pc_leak(
            {
                ("Post Processing", "chain"): "ssao_hq,godrays,bloomlinear",
                ("Navigator", "max navmeshdb file size"): str(8 * 1024**3),
            }
        )
        self.assertTrue(any("post-processing chain" in error for error in errors))
        self.assertTrue(any("navmeshdb" in error for error in errors))

    def test_resolution_key_is_rejected(self) -> None:
        errors = check_no_pc_leak({("Video", "resolution x"): "1920"})
        self.assertTrue(any("launcher" in error for error in errors))

    def test_launcher_owned_key_is_rejected(self) -> None:
        errors = check_no_pc_leak({("Groundcover", "enabled"): "true"})
        self.assertTrue(errors)


class DiffTests(unittest.TestCase):
    def test_diff_classifies_dropped_replaced_and_kept(self) -> None:
        source = {
            ("Navigator", "max navmeshdb file size"): str(8 * 1024**3),
            ("Post Processing", "chain"): "ssao_hq",
            ("Camera", "viewing distance"): "7168.0",
            ("Lua", "lua num threads"): "1",
            ("Windows", "stats x"): "0.1",
        }
        generated = {
            ("Camera", "viewing distance"): "4096.0",
            ("Lua", "lua num threads"): "1",
        }
        diff = diff_source_settings(source, generated)
        self.assertEqual(diff.source_total, 5)
        dropped = {(item["section"], item["key"]) for item in diff.dropped}
        self.assertIn(("Navigator", "max navmeshdb file size"), dropped)
        self.assertIn(("Post Processing", "chain"), dropped)
        self.assertIn(("Windows", "stats x"), dropped)
        replaced = {(item["section"], item["key"]) for item in diff.replaced}
        self.assertEqual(replaced, {("Camera", "viewing distance")})
        self.assertEqual(diff.kept_same[0]["key"], "lua num threads")


if __name__ == "__main__":
    unittest.main()
