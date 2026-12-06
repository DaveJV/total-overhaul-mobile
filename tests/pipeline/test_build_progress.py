from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from pipeline_fixtures import make_fixture, write_config

from total_overhaul_mobile.pipeline.build import STAGES, BuildError, run_build
from total_overhaul_mobile.pipeline.config import load_config


class ProgressShapeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = make_fixture(self.root)
        self.config = load_config(
            write_config(self.root / "config.toml", self.fixture)
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_stage_events_have_exactly_the_documented_keys(self) -> None:
        events: list[dict] = []
        result = run_build(self.config, progress=events.append)
        self.assertTrue(result.payload_digest)

        started = [event for event in events if event["event"] == "stage_started"]
        finished = [event for event in events if event["event"] == "stage_finished"]
        self.assertEqual([event["stage"] for event in started], list(STAGES))
        self.assertEqual([event["index"] for event in started], list(range(7)))
        self.assertTrue(all(event["stage_count"] == 7 for event in started))
        self.assertTrue(all(event["resumed"] is False for event in started))
        self.assertEqual([event["stage"] for event in finished], list(STAGES))
        for event in started + finished:
            self.assertEqual(
                set(event),
                {"event", "stage", "index", "stage_count", "resumed"},
            )

        items = [event for event in events if event["event"] == "items"]
        self.assertTrue(items)
        self.assertEqual(
            {event["stage"] for event in items}, {"textures", "assemble"}
        )
        for event in items:
            self.assertEqual(set(event), {"event", "stage", "done", "total"})
            self.assertGreaterEqual(event["done"], 1)
            self.assertGreaterEqual(event["total"], event["done"])

    def test_through_reduces_stage_count(self) -> None:
        events: list[dict] = []
        run_build(self.config, through="texture-plan", progress=events.append)
        started = [event for event in events if event["event"] == "stage_started"]
        self.assertEqual(
            [event["stage"] for event in started],
            ["inventory", "mobile-config", "texture-plan"],
        )
        self.assertTrue(all(event["stage_count"] == 3 for event in started))
        self.assertFalse(
            any(event["event"] == "items" for event in events)
        )


class CancelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = make_fixture(self.root)
        self.config = load_config(
            write_config(self.root / "config.toml", self.fixture)
        )
        self.reference = run_build(
            load_config(
                write_config(
                    self.root / "reference.toml",
                    self.fixture,
                    staging=self.root / "reference-out",
                )
            )
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_cancel_at_a_stage_boundary_then_resume_matches(self) -> None:
        cancel = threading.Event()

        def progress(event: dict) -> None:
            if event["event"] == "stage_finished" and event["stage"] == "inventory":
                cancel.set()

        with self.assertRaises(BuildError) as caught:
            run_build(self.config, progress=progress, cancel=cancel)
        self.assertEqual(caught.exception.code, "cancelled")
        self.assertEqual(caught.exception.stage, "inventory")

        cancel.clear()
        resumed = run_build(self.config)
        self.assertTrue(resumed.stages["inventory"]["resumed"])
        self.assertEqual(resumed.payload_digest, self.reference.payload_digest)

    def test_cancel_mid_textures_then_resume_matches(self) -> None:
        cancel = threading.Event()

        def progress(event: dict) -> None:
            if (
                event["event"] == "items"
                and event["stage"] == "textures"
                and event["done"] >= 1
            ):
                cancel.set()

        with self.assertRaises(BuildError) as caught:
            run_build(self.config, progress=progress, cancel=cancel)
        self.assertEqual(caught.exception.code, "cancelled")
        self.assertEqual(caught.exception.stage, "textures")

        cancel.clear()
        resumed = run_build(self.config)
        self.assertFalse(resumed.stages["textures"]["resumed"])
        self.assertTrue(resumed.stages["textures"]["directory"])
        self.assertEqual(resumed.payload_digest, self.reference.payload_digest)

    def test_cancel_mid_assembly_then_resume_matches(self) -> None:
        cancel = threading.Event()

        def progress(event: dict) -> None:
            if (
                event["event"] == "items"
                and event["stage"] == "assemble"
                and event["done"] >= 1
            ):
                cancel.set()

        with self.assertRaises(BuildError) as caught:
            run_build(self.config, progress=progress, cancel=cancel)
        self.assertEqual(caught.exception.code, "cancelled")
        self.assertEqual(caught.exception.stage, "assemble")

        cancel.clear()
        resumed = run_build(self.config)
        self.assertFalse(resumed.stages["assemble"]["resumed"])
        summary = json.loads(
            (
                Path(resumed.stages["assemble"]["directory"])
                / "assembly-summary.json"
            ).read_text(encoding="utf-8")
        )
        self.assertGreaterEqual(summary["skipped_resumed"], 1)
        self.assertEqual(resumed.payload_digest, self.reference.payload_digest)


class FailureStageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = make_fixture(self.root)
        self.config_path = write_config(
            self.root / "config.toml", self.fixture
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_stage_failure_sets_the_running_stage(self) -> None:
        text = self.config_path.read_text(encoding="utf-8")
        text = "\n".join(
            line for line in text.splitlines() if "compatibility" not in line
        )
        self.config_path.write_text(text + "\n", encoding="utf-8")
        with self.assertRaises(BuildError) as caught:
            run_build(load_config(self.config_path), through="assemble")
        self.assertEqual(caught.exception.code, "compatibility_clearance_missing")
        self.assertEqual(caught.exception.stage, "assemble")

    def test_zero_sources_fail_closed(self) -> None:
        empty = self.root / "empty-src"
        empty.mkdir()
        with self.assertRaises(BuildError) as caught:
            run_build(load_config(self.config_path), src_root=empty)
        self.assertEqual(caught.exception.code, "code_digest_unavailable")
        self.assertIsNone(caught.exception.stage)


class BlockerSurfaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = make_fixture(self.root)
        self.config = load_config(
            write_config(self.root / "config.toml", self.fixture)
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_deployment_blockers_survive_a_resumed_assemble_stage(self) -> None:
        document = json.loads(
            self.fixture["compatibility"].read_text(encoding="utf-8")
        )
        document["unknowns"] = ["lua_api: 0.51 surface - untested"]
        self.fixture["compatibility"].write_text(
            json.dumps(document), encoding="utf-8"
        )

        result = run_build(self.config)
        codes = {item["code"] for item in result.deployment_blockers}
        self.assertIn("compatibility_unresolved", codes)
        self.assertIn("target_filesystem_unproven", codes)
        for item in result.deployment_blockers:
            self.assertEqual(set(item) >= {"code", "detail", "samples"}, True)

        payload = result.to_json()
        self.assertEqual(
            payload["deployment_blockers"], result.deployment_blockers
        )
        summary = json.loads(
            (
                Path(result.stages["assemble"]["directory"])
                / "assembly-summary.json"
            ).read_text(encoding="utf-8")
        )
        self.assertEqual(
            summary["deployment_blockers"], result.deployment_blockers
        )

        resumed = run_build(self.config)
        self.assertTrue(resumed.stages["assemble"]["resumed"])
        self.assertEqual(
            resumed.deployment_blockers, result.deployment_blockers
        )

    def test_no_assemble_stage_means_no_blockers(self) -> None:
        result = run_build(self.config, through="textures")
        self.assertEqual(result.deployment_blockers, [])
        self.assertEqual(result.to_json()["deployment_blockers"], [])


if __name__ == "__main__":
    unittest.main()
