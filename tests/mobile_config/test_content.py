from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.mobile_config.content import _find_case_variants, build_content_plan
from total_overhaul_mobile.mobile_config.paths import build_layout
from total_overhaul_mobile.mobile_config.profile import SourceProfile

from mc_fixtures import TARGET_ROOT


class ContentPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.game = self.root / "game"
        self.mod_a = self.root / "mod_a"
        self.mod_b = self.root / "mod_b"
        for directory in (self.game, self.mod_a, self.mod_b):
            directory.mkdir(parents=True, exist_ok=True)
        (self.game / "Morrowind.esm").write_text("m", encoding="utf-8")
        (self.game / "Morrowind.bsa").write_text("b", encoding="utf-8")
        (self.mod_a / "Small.esp").write_text("s", encoding="utf-8")
        (self.mod_a / "grass.esp").write_text("g", encoding="utf-8")
        (self.mod_b / "Plugin.esp").write_text("p", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _profile(
        self,
        *,
        content: list[str] | None = None,
        groundcover: list[str] | None = None,
        fallback: list[str] | None = None,
        data_dirs: list[str] | None = None,
    ) -> SourceProfile:
        return SourceProfile(
            data_dirs=data_dirs or [str(self.game), str(self.mod_a), str(self.mod_b)],
            fallback_archives=fallback if fallback is not None else ["Morrowind.bsa"],
            content=content
            if content is not None
            else ["Morrowind.esm", "Small.esp", "Plugin.esp"],
            groundcover=groundcover if groundcover is not None else ["grass.esp"],
            encoding="win1252",
        )

    def _plan(self, profile: SourceProfile):
        layout = build_layout(
            profile.data_dirs,
            target_root=TARGET_ROOT,
            engine_vfs_dir=profile.engine_vfs_dir,
        )
        dirs = [str(directory) for directory in (self.game, self.mod_a, self.mod_b)]
        return build_content_plan(
            profile,
            effective_dirs=dirs,
            included_dirs=layout.included_sources(),
        )

    def test_exact_order_is_preserved(self) -> None:
        content = ["Plugin.esp", "Morrowind.esm", "Small.esp"]
        plan = self._plan(self._profile(content=content))
        self.assertEqual(plan.errors, [])
        self.assertEqual(plan.content, content)
        self.assertEqual([item["name"] for item in plan.content_found], content)

    def test_missing_content_is_an_error(self) -> None:
        plan = self._plan(
            self._profile(content=["Morrowind.esm", "Missing.esp"])
        )
        self.assertTrue(any("Missing.esp" in error for error in plan.errors))

    def test_duplicate_content_is_an_error(self) -> None:
        plan = self._plan(
            self._profile(content=["Morrowind.esm", "Morrowind.esm"])
        )
        self.assertTrue(any("repeats" in error for error in plan.errors))

    def test_missing_groundcover_is_an_error(self) -> None:
        plan = self._plan(self._profile(groundcover=["Missing.esp"]))
        self.assertTrue(any("groundcover" in error for error in plan.errors))

    def test_missing_fallback_is_an_error(self) -> None:
        plan = self._plan(self._profile(fallback=["Missing.bsa"]))
        self.assertTrue(any("Missing.bsa" in error for error in plan.errors))

    def test_fallback_resolution_is_ordered(self) -> None:
        (self.mod_b / "Extra.bsa").write_text("x", encoding="utf-8")
        plan = self._plan(
            self._profile(fallback=["Morrowind.bsa", "Extra.bsa"])
        )
        self.assertEqual(plan.errors, [])
        self.assertEqual(
            [item["name"] for item in plan.fallback_resolved],
            ["Morrowind.bsa", "Extra.bsa"],
        )

    def test_content_only_in_excluded_dir_is_an_error(self) -> None:
        engine = self.root / "engine"
        engine.mkdir()
        (engine / "EngineOnly.esp").write_text("e", encoding="utf-8")
        profile = self._profile(content=["EngineOnly.esp"])
        layout = build_layout(
            [str(engine), str(self.game), str(self.mod_a), str(self.mod_b)],
            target_root=TARGET_ROOT,
            engine_vfs_dir="",
        )
        # Simulate an engine-owned exclusion by excluding the first mapping.
        included = layout.included_sources()[1:]
        plan = build_content_plan(
            profile,
            effective_dirs=[str(engine), str(self.game), str(self.mod_a), str(self.mod_b)],
            included_dirs=included,
        )
        self.assertTrue(any("excluded" in error for error in plan.errors))

    def test_case_variant_detection_is_ascii_only(self) -> None:
        self.assertEqual(
            _find_case_variants(["Small.esp", "small.esp", "other.esp"]),
            [["Small.esp", "small.esp"]],
        )
        self.assertEqual(_find_case_variants(["Ä.esp", "ä.esp"]), [])

    def test_case_variant_top_level_names_are_an_error(self) -> None:
        (self.mod_a / "small.esp").write_text("s2", encoding="utf-8")
        # Windows filesystems collapse a case-only rename; skip the filesystem
        # half when both spellings cannot coexist, but keep the pure unit test.
        spellings = [
            path.name
            for path in self.mod_a.iterdir()
            if path.name.lower() == "small.esp"
        ]
        if len(spellings) < 2:
            self.skipTest("case-sensitive filesystem required")
        plan = self._plan(self._profile())
        self.assertTrue(any("case-variant" in error for error in plan.errors))

    def test_summary_cross_check_mismatch_is_an_error(self) -> None:
        profile = self._profile()
        profile.content_report = {"content_total": 99}
        plan = self._plan(profile)
        self.assertTrue(any("content_total" in error for error in plan.errors))


if __name__ == "__main__":
    unittest.main()
