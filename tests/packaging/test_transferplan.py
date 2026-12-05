from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from transfer_fixtures import (
    CONFIG_ROOT,
    aux_config,
    digest,
    sample_files,
    write_final_manifest,
    write_payload,
)

from total_overhaul_mobile.packaging.transferplan import (
    AuxiliaryFile,
    PlanRefused,
    build_transfer_plan,
    load_auxiliary_files,
    load_transfer_plan,
)


class PlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.files = sample_files(4)
        self.payload = self.root / "payload"
        write_payload(self.payload, self.files)
        self.manifest = write_final_manifest(
            self.root / "final-manifest.jsonl", self.files
        )

    def tearDown(self) -> None:
        self._temp.cleanup()

    def test_plan_matches_manifest_and_payload(self) -> None:
        plan = load_transfer_plan(self.manifest, self.payload)
        self.assertEqual(plan.total_files, len(self.files))
        self.assertEqual(plan.total_bytes, sum(len(v) for v in self.files.values()))
        self.assertEqual(plan.payload_digest, digest(self.manifest.read_bytes()))
        self.assertNotEqual(plan.plan_digest, plan.payload_digest)
        self.assertTrue(all(entry.sha256 for entry in plan.entries))

    def test_plan_digest_is_stable_and_content_sensitive(self) -> None:
        first = load_transfer_plan(self.manifest, self.payload)
        second = load_transfer_plan(self.manifest, self.payload)
        self.assertEqual(first.plan_digest, second.plan_digest)
        changed = build_transfer_plan(
            [
                entry.__class__(
                    target_relative=entry.target_relative,
                    local_path=entry.local_path,
                    bytes=entry.bytes,
                    sha256=entry.sha256,
                )
                for entry in first.entries
            ][:-1]
        )
        self.assertNotEqual(first.plan_digest, changed.plan_digest)

    def test_manifest_size_mismatch_is_refused(self) -> None:
        rows = [
            json.loads(line)
            for line in self.manifest.read_text(encoding="utf-8").splitlines()
        ]
        rows[0]["bytes"] += 1
        self.manifest.write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
        )
        with self.assertRaises(PlanRefused) as context:
            load_transfer_plan(self.manifest, self.payload)
        self.assertEqual(context.exception.code, "payload_size_mismatch")

    def test_unsafe_target_path_is_refused(self) -> None:
        self.manifest.write_text(
            json.dumps(
                {"target_relative": "../escape.bin", "bytes": 1, "sha256": None}
            )
            + "\n",
            encoding="utf-8",
        )
        with self.assertRaises(PlanRefused) as context:
            load_transfer_plan(self.manifest, self.payload)
        self.assertEqual(context.exception.code, "unsafe_target_path")

    def test_duplicate_target_is_refused(self) -> None:
        relative = sorted(self.files)[0]
        row = {
            "target_relative": relative,
            "bytes": len(self.files[relative]),
            "sha256": digest(self.files[relative]),
        }
        self.manifest.write_text(
            "\n".join(json.dumps(row) for _ in range(2)) + "\n", encoding="utf-8"
        )
        with self.assertRaises(PlanRefused) as context:
            load_transfer_plan(self.manifest, self.payload)
        self.assertEqual(context.exception.code, "duplicate_target_path")

    def test_missing_payload_file_is_refused(self) -> None:
        (self.payload / sorted(self.files)[0]).unlink()
        with self.assertRaises(PlanRefused) as context:
            load_transfer_plan(self.manifest, self.payload)
        self.assertEqual(context.exception.code, "payload_file_missing")

    def test_config_and_launcher_names_are_critical(self) -> None:
        files = {
            "Data Files/openmw.cfg": b"content=Morrowind.esm\n",
            "Data Files/data.bin": b"data",
        }
        payload = self.root / "critical"
        write_payload(payload, files)
        manifest = write_final_manifest(self.root / "critical.jsonl", files)
        plan = load_transfer_plan(manifest, payload)
        critical = {entry.target_relative for entry in plan.entries if entry.critical}
        self.assertIn("Data Files/openmw.cfg", critical)
        self.assertNotIn("Data Files/data.bin", critical)

    def test_auxiliary_files_must_stay_under_config_root(self) -> None:
        item = aux_config(self.root, "openmw.cfg")
        loaded = load_auxiliary_files([item], config_root=CONFIG_ROOT)
        self.assertEqual(loaded[0].remote_path, f"{CONFIG_ROOT}/openmw.cfg")
        outside = AuxiliaryFile(
            local_path=item.local_path,
            remote_path="/storage/emulated/0/elsewhere/openmw.cfg",
            sha256=item.sha256,
        )
        with self.assertRaises(PlanRefused) as context:
            load_auxiliary_files([outside], config_root=CONFIG_ROOT)
        self.assertEqual(context.exception.code, "config_path_outside_root")

    def test_auxiliary_config_path_is_revalidated(self) -> None:
        item = aux_config(self.root, "openmw.cfg")
        bad = AuxiliaryFile(
            local_path=item.local_path,
            remote_path=f"{CONFIG_ROOT}/../escape.cfg",
            sha256=item.sha256,
        )
        with self.assertRaises(PlanRefused):
            load_auxiliary_files([bad], config_root=CONFIG_ROOT)


if __name__ == "__main__":
    unittest.main()
