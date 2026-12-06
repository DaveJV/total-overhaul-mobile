from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from total_overhaul_mobile.pipeline.stages import (
    StageEngine,
    code_digest,
    python_sources,
    stage_key,
)
from total_overhaul_mobile.pipeline.util import sha256_file


class StageKeyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.src = self.root / "src"
        self.src.mkdir()
        (self.src / "module.py").write_text("VALUE = 1\n", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def key(self, **changes):
        payload = {
            "stage": "textures",
            "contract_version": "1",
            "code_digest": code_digest(self.src),
            "inputs": {"manifest": "a"},
            "params": {"tier": 1024},
            "tools": {"encoder": {"sha256": "b"}},
            "upstream": {"texture-plan": "c"},
        }
        payload.update(changes)
        return stage_key(**payload)

    def test_identical_inputs_give_identical_key(self) -> None:
        self.assertEqual(self.key(), self.key())

    def test_every_component_changes_the_key(self) -> None:
        baseline = self.key()
        variants = [
            self.key(params={"tier": 2048}),
            self.key(inputs={"manifest": "b"}),
            self.key(tools={"encoder": {"sha256": "d"}}),
            self.key(upstream={"texture-plan": "d"}),
            self.key(code_digest="0" * 64),
            self.key(contract_version="2"),
        ]
        for variant in variants:
            self.assertNotEqual(baseline, variant)

    def test_code_digest_changes_with_source(self) -> None:
        before = code_digest(self.src)
        (self.src / "module.py").write_text("VALUE = 2\n", encoding="utf-8")
        after = code_digest(self.src)
        self.assertNotEqual(before, after)


class StageEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.src = self.root / "src"
        self.src.mkdir()
        (self.src / "module.py").write_text("VALUE = 1\n", encoding="utf-8")
        self.out = self.root / "out"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def run_stage(self, engine: StageEngine, tier: int) -> tuple[object, str]:
        ctx = engine.start(
            "textures", inputs={"manifest": "abc"}, params={"tier": tier}
        )
        if not ctx.resumed:
            marker = ctx.output("marker.txt")
            marker.write_text(f"tier={tier}\n", encoding="utf-8")
            ctx.complete({"marker": marker})
        return ctx, sha256_file(ctx.output("marker.txt"))

    def test_tier_change_creates_new_directory_and_keeps_old_bytes(self) -> None:
        engine = StageEngine(self.out, src_root=self.src)
        first, first_hash = self.run_stage(engine, 1024)
        second, second_hash = self.run_stage(engine, 2048)
        self.assertNotEqual(first.directory, second.directory)
        self.assertEqual(first_hash, sha256_file(first.output("marker.txt")))
        self.assertIn("tier=1024", first.output("marker.txt").read_text(encoding="utf-8"))
        self.assertIn("tier=2048", second.output("marker.txt").read_text(encoding="utf-8"))

    def test_complete_stage_resumes_at_same_key(self) -> None:
        engine = StageEngine(self.out, src_root=self.src)
        first, _ = self.run_stage(engine, 1024)
        resumed, _ = self.run_stage(engine, 1024)
        self.assertTrue(resumed.resumed)
        self.assertEqual(first.key, resumed.key)
        import json

        record = json.loads(
            (first.directory / "stage-record.json").read_text(encoding="utf-8")
        )
        for field in (
            "stage",
            "contract_version",
            "code_digest",
            "inputs",
            "params",
            "tools",
            "upstream",
            "key",
            "status",
        ):
            self.assertIn(field, record)
        self.assertEqual(record["status"], "complete")
        self.assertEqual(record["key"], first.key)

    def test_missing_output_is_not_resumed(self) -> None:
        engine = StageEngine(self.out, src_root=self.src)
        first, _ = self.run_stage(engine, 1024)
        first.output("marker.txt").unlink()
        rerun, _ = self.run_stage(engine, 1024)
        self.assertFalse(rerun.resumed)
        self.assertTrue(rerun.output("marker.txt").is_file())

    def test_clean_lists_only_non_current_directories(self) -> None:
        engine = StageEngine(self.out, src_root=self.src)
        first, _ = self.run_stage(engine, 1024)
        self.run_stage(engine, 2048)
        candidates = engine.clean_candidates()
        self.assertIn(first.directory.resolve(), [item.resolve() for item in candidates])
        self.assertEqual(len(candidates), 1)


class FrozenDigestTests(unittest.TestCase):
    def test_an_empty_source_tree_has_no_sources(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(python_sources(tmp), ())

    def test_frozen_layout_copy_of_the_package_keeps_the_same_digest(self) -> None:
        import shutil

        package_root = Path(__file__).resolve().parents[2] / "src" / "total_overhaul_mobile"
        with tempfile.TemporaryDirectory() as tmp:
            frozen = Path(tmp) / "_internal" / "total_overhaul_mobile"
            shutil.copytree(package_root, frozen)
            source_digest = code_digest(package_root)
            self.assertTrue(source_digest)
            self.assertEqual(source_digest, code_digest(frozen))


if __name__ == "__main__":
    unittest.main()
