from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.mobile_config.generate import (
    GenerateOptions,
    PlanError,
    build_plan,
    write_outputs,
)
from total_overhaul_mobile.mobile_config.profile import GIB
from total_overhaul_mobile.mobile_config.settings import parse_settings_text
from total_overhaul_mobile.mobile_config.validate import (
    parse_openmw_text,
    validate_override_against_plan,
)

from mc_fixtures import TARGET_ROOT, make_profile


def options(**overrides) -> GenerateOptions:
    values = dict(
        target_root=TARGET_ROOT,
        preset="balanced",
        free_space_gib=100,
    )
    values.update(overrides)
    return GenerateOptions(**values)


class PlanBuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.synthetic = make_profile(self.root)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_plan_validates_and_preserves_order(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        self.assertEqual(bundle.validation.errors, [])
        parsed = parse_openmw_text(bundle.openmw_cfg)
        self.assertEqual(parsed["error"], None)
        self.assertEqual(parsed["content"], self.synthetic.profile.content)
        self.assertEqual(parsed["groundcover"], self.synthetic.profile.groundcover)
        self.assertEqual(
            parsed["fallback_archives"], self.synthetic.profile.fallback_archives
        )
        self.assertEqual(parsed["encoding"], "win1252")
        self.assertEqual(
            parsed["data_dirs"],
            [
                f"{TARGET_ROOT}/Data Files",
                f"{TARGET_ROOT}/mod-0000",
                f"{TARGET_ROOT}/mod-0001",
            ],
        )

    def test_override_matches_plan_mapping_and_content(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        report = validate_override_against_plan(bundle.plan, bundle.override.text)
        self.assertEqual(report.errors, [])
        self.assertIn(
            "override_engine_data_preserved",
            {check.name for check in report.checks},
        )
        # The mapping, not the override block, drives the expected data order.
        mappings = [
            item["target_path"] for item in bundle.plan["target"]["layout"]["mappings"]
        ]
        parsed = parse_openmw_text(bundle.override.text)
        self.assertEqual(parsed["data_dirs"][1 : 1 + len(mappings)], mappings)

    def test_plan_validation_rejects_a_removed_mapping_line(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        text = bundle.override.text.replace(f'data="{TARGET_ROOT}/mod-0001"\n', "")
        report = validate_override_against_plan(bundle.plan, text)
        self.assertTrue(report.errors)

    def test_engine_owned_dirs_are_excluded(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        excluded = {Path(item["source_path"]).name for item in bundle.layout.excluded}
        self.assertIn("vfs", excluded)
        self.assertIn("vfs-mw", excluded)

    def test_settings_round_trip(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        parsed, duplicates = parse_settings_text(bundle.settings_cfg)
        self.assertEqual(duplicates, [])
        self.assertEqual(parsed, bundle.settings_values)
        self.assertEqual(parsed[("Shaders", "max lights")], "6")
        self.assertEqual(parsed[("Camera", "viewing distance")], "4096.0")

    def test_no_defaults_overrides(self) -> None:
        bundle = build_plan(
            self.synthetic.profile, options(include_defaults_overrides=False)
        )
        parsed, _ = parse_settings_text(bundle.settings_cfg)
        self.assertNotIn(("Camera", "viewing distance"), parsed)
        self.assertNotIn(("Video", "framerate limit"), parsed)
        self.assertEqual(bundle.validation.errors, [])

    def test_static_blockers_are_reported(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        codes = {item["code"] for item in bundle.plan["blockers"]}
        self.assertIn("launcher_rewrites_global_cfg", codes)
        self.assertIn("launcher_injects_content", codes)
        self.assertIn("launcher_owns_settings", codes)
        self.assertIn("transformation_disabled", codes)
        self.assertIn("target_filesystem_folding_unprobed", codes)
        self.assertIn("gl4es_runtime_unprobed", codes)
        self.assertIn("override_runtime_unverified", codes)
        self.assertIn("override_requires_launcher_preference_write", codes)
        self.assertNotIn("budget_exceeds_hard_cap", codes)

    def test_budget_blocker_when_payload_exceeds_hard_cap(self) -> None:
        profile = make_profile(self.root, payload_gib=98.4).profile
        bundle = build_plan(profile, options(free_space_gib=77))
        self.assertEqual(bundle.plan["budget"]["hard_cap_status"], "exceeds_hard_cap")
        codes = {item["code"] for item in bundle.plan["blockers"]}
        self.assertIn("budget_exceeds_hard_cap", codes)
        self.assertTrue(
            any(
                check.name == "budget_hard_cap" and check.status == "warn"
                for check in bundle.validation.checks
            )
        )

    def test_pc_settings_are_not_copied(self) -> None:
        settings_path = self.root / "pc-settings.cfg"
        settings_path.write_text(
            "\n".join(
                [
                    "[Navigator]",
                    "max navmeshdb file size = 8589934592",
                    "[Post Processing]",
                    "chain = ssao_hq,godrays,bloomlinear",
                    "[Video]",
                    "resolution x = 1920",
                    "resolution y = 1080",
                    "[Shadows]",
                    "shadow map resolution = 4096",
                    "[Camera]",
                    "viewing distance = 7168.0",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        bundle = build_plan(
            self.synthetic.profile, options(), source_settings_path=settings_path
        )
        parsed, _ = parse_settings_text(bundle.settings_cfg)
        self.assertNotIn(("Post Processing", "chain"), parsed)
        self.assertNotIn(("Video", "resolution x"), parsed)
        self.assertNotIn(("Shadows", "shadow map resolution"), parsed)
        self.assertEqual(bundle.settings_values[("Navigator", "max navmeshdb file size")], str(256 * 1024**2))
        diff = bundle.settings_diff
        dropped = {(item["section"], item["key"]) for item in diff.dropped}
        self.assertIn(("Post Processing", "chain"), dropped)
        self.assertIn(("Video", "resolution x"), dropped)
        replaced = {(item["section"], item["key"]) for item in diff.replaced}
        self.assertIn(("Camera", "viewing distance"), replaced)

    def test_report_states_limit(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        self.assertIn("does not certify", bundle.report_markdown)
        self.assertIn("## Blockers", bundle.report_markdown)
        self.assertIn("launcher_rewrites_global_cfg", bundle.report_markdown)
        self.assertIn("User-config override candidate", bundle.report_markdown)
        self.assertIn("1024", bundle.report_markdown)
        self.assertIn("LIBGL_SHRINK", bundle.report_markdown)
        self.assertIn("Packaging notes", bundle.report_markdown)

    def test_windows_target_root_is_rejected(self) -> None:
        with self.assertRaises(PlanError):
            GenerateOptions(target_root=r"C:\OpenMW\data").validate()

    def test_data_files_root_is_rejected(self) -> None:
        with self.assertRaises(PlanError):
            GenerateOptions(target_root="/storage/emulated/0/Games/Morrowind/Data Files").validate()

    def test_fixed_resolution_is_a_launcher_recommendation(self) -> None:
        bundle = build_plan(
            self.synthetic.profile, options(resolution="1280x720")
        )
        self.assertEqual(
            bundle.plan["launcher"]["recommendations"]["pref_customResolution"],
            "1280x720",
        )
        parsed, _ = parse_settings_text(bundle.settings_cfg)
        self.assertNotIn(("Video", "resolution x"), parsed)
        self.assertNotIn(("Video", "resolution y"), parsed)

    def test_transform_cannot_be_enabled(self) -> None:
        with self.assertRaises(PlanError):
            options(allow_transform=True).validate()

    def test_only_the_1024_texture_tier_is_allowed(self) -> None:
        options().validate()
        with self.assertRaises(PlanError):
            options(texture_tier="2048").validate()
        with self.assertRaises(PlanError):
            options(texture_tier="native").validate()

    def test_texture_policy_and_saves_are_explicit(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        policy = bundle.plan["texture_policy"]
        self.assertEqual(policy["tier"], "1024")
        self.assertEqual(policy["allowed_tiers"], ["1024"])
        self.assertEqual(policy["mip_policy"], "reuse_existing_dds_mips")
        self.assertEqual(policy["resampling"], "disabled_by_default")
        self.assertEqual(policy["preserve_semantics"], ["normal", "specular"])
        self.assertFalse(policy["runtime_verified"])
        self.assertFalse(bundle.plan["saves"]["pc_saves_copied"])
        self.assertFalse(bundle.plan["saves"]["saves_included"])

    def test_target_storage_evidence_is_recorded(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        storage = bundle.plan["target"]["storage_evidence"]
        self.assertEqual(storage["phone_free_gib"], 77)
        self.assertTrue(storage["case_probe"]["upper_resolves"])
        self.assertTrue(storage["case_probe"]["lower_resolves"])
        self.assertFalse(storage["app_data_dir_present"])
        self.assertEqual(storage["device_proof"], "pending")

    def test_override_candidate_is_part_of_the_plan(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        override = bundle.plan["override"]
        self.assertTrue(override["runtime_verified"] is False)
        self.assertTrue(override["device_write_required"] is True)
        self.assertEqual(override["replace"], [
            "data",
            "content",
            "groundcover",
            "fallback-archive",
        ])
        self.assertNotIn("config", override["replace"])
        self.assertIn("launcher-settings.omwscripts", override["content"])
        self.assertIn("openmw-user-override.cfg", bundle.artifacts)
        self.assertIn("packaging-notes.json", bundle.artifacts)

    def test_mappings_format_is_stable(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        mapping = bundle.plan["target"]["layout"]["mappings"][0]
        self.assertEqual(
            set(mapping),
            {
                "source_path",
                "target_relative",
                "target_path",
                "kind",
                "label",
                "reason",
            },
        )

    def test_engine_owned_sources_are_classified_for_packaging(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        packaging = bundle.plan["packaging"]
        names = {
            Path(item["source_path"]).name
            for item in packaging["engine_owned_sources"]
        }
        self.assertIn("vfs", names)
        self.assertIn("vfs-mw", names)
        for item in packaging["engine_owned_sources"]:
            self.assertEqual(item["classification"], "engine")
            self.assertFalse(item["include_in_payload"])

    def test_libgl_shrink_defaults_to_the_preset(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        shrink = bundle.plan["libgl_shrink"]
        self.assertEqual(shrink["preference"], "pref_textureShrinking_v2")
        self.assertEqual(shrink["selected"], "medium")
        self.assertEqual(shrink["env_value"], "7")
        self.assertFalse(shrink["runtime_verified"])

    def test_libgl_shrink_can_be_overridden(self) -> None:
        bundle = build_plan(self.synthetic.profile, options(libgl_shrink="high"))
        shrink = bundle.plan["libgl_shrink"]
        self.assertEqual(shrink["selected"], "high")
        self.assertEqual(shrink["env_value"], "6")
        self.assertEqual(
            bundle.plan["launcher"]["recommendations"]["pref_textureShrinking_v2"],
            "high",
        )


class OutputTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.synthetic = make_profile(self.root)
        self.out = self.root / "out"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_dry_run_writes_nothing(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        result = write_outputs(bundle, self.out, dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertFalse(self.out.exists())

    def test_write_outputs_and_hashes(self) -> None:
        bundle = build_plan(self.synthetic.profile, options())
        result = write_outputs(bundle, self.out)
        self.assertFalse(result["dry_run"])
        for name in (
            "openmw.cfg",
            "openmw-user-override.cfg",
            "settings.cfg",
            "config-plan.json",
            "launcher-recommendations.json",
            "packaging-notes.json",
            "performance-protocol.json",
            "performance-protocol.md",
            "report.md",
            "artifacts.json",
        ):
            self.assertTrue((self.out / name).is_file(), name)
        artifacts = json.loads((self.out / "artifacts.json").read_text(encoding="utf-8"))
        for name, item in artifacts["files"].items():
            self.assertEqual(len(item["sha256"]), 64, name)
        plan = json.loads((self.out / "config-plan.json").read_text(encoding="utf-8"))
        self.assertFalse(plan["transformation"]["enabled"])
        self.assertEqual(plan["gate_status"]["G0"], "provisional")
        self.assertEqual(plan["gate_status"]["G0.5"], "provisional")

    def test_repo_output_is_refused(self) -> None:
        repo = self.root / "repo"
        (repo / ".git").mkdir(parents=True)
        bundle = build_plan(self.synthetic.profile, options())
        with self.assertRaises(PlanError):
            write_outputs(bundle, repo / "out")

    def test_manifest_guard_accepts_keep_rows(self) -> None:
        manifest = self.root / "manifest.jsonl"
        manifest.write_text(
            json.dumps(
                {
                    "schema_version": "1.1",
                    "asset_id": "a",
                    "decision": "keep",
                    "output_path": None,
                    "output_bytes": None,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        bundle = build_plan(
            self.synthetic.profile, options(), manifest_path=manifest
        )
        self.assertEqual(bundle.validation.errors, [])
        self.assertEqual(bundle.plan["manifest"]["decisions"], {"keep": 1})

    def test_manifest_guard_rejects_transform(self) -> None:
        manifest = self.root / "manifest.jsonl"
        manifest.write_text(
            json.dumps(
                {
                    "schema_version": "1.1",
                    "asset_id": "a",
                    "decision": "transform",
                    "output_path": "x.dds",
                    "output_bytes": 10,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        bundle = build_plan(
            self.synthetic.profile, options(), manifest_path=manifest
        )
        self.assertTrue(bundle.validation.errors)
        self.assertIn("manifest_no_unapproved_transform", {
            check.name for check in bundle.validation.checks if check.status == "fail"
        })


if __name__ == "__main__":
    unittest.main()
