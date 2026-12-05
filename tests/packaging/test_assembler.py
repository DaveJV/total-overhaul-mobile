from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from total_overhaul_mobile.packaging.assembler import (
    StagingInterrupted,
    StagingRefused,
    assemble,
)
from total_overhaul_mobile.packaging.model import Blocker, PlanEntry, StagingPlan

from pkg_fixtures import sha256_bytes, write_file


def entry(
    *,
    target: str,
    source: Path,
    data: bytes,
    role: str = "loose",
    copy_mode: str = "source-copy",
    sha: str | None = None,
) -> PlanEntry:
    return PlanEntry(
        asset_ids=(target,),
        role=role,
        relative_path=target,
        output_path=target,
        source_path=str(source),
        origin_source_path=str(source),
        kind="archive" if role == "container" else "texture",
        bytes=len(data),
        sha256=sha if sha is not None else sha256_bytes(data),
        decision="keep",
        effective=True if role == "loose" else None,
        layer_index=1,
        copy_mode=copy_mode,
    )


def simple_plan(root: Path) -> tuple[StagingPlan, dict[str, bytes]]:
    data = {
        "Textures/a.dds": b"texture-bytes",
        "Morrowind.bsa": b"BSA-CONTAINER-BYTES",
    }
    entries = []
    for index, (target, content) in enumerate(data.items()):
        source = write_file(root, f"src/{target}", content)
        entries.append(
            entry(
                target=target,
                source=source,
                data=content,
                role="container" if target.endswith(".bsa") else "loose",
                copy_mode="container-copy" if target.endswith(".bsa") else "source-copy",
            )
        )
    plan = StagingPlan(
        generated_at="2026-12-05T00:00:00Z",
        device_serial="TEST-SERIAL",
        entries=entries,
        required_bytes=sum(len(value) for value in data.values()),
    )
    return plan, data


class AssemblerTests(unittest.TestCase):
    def test_dry_run_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, _ = simple_plan(tmp)
            staging = tmp / "staging"
            result = assemble(plan, staging, dry_run=True)
            self.assertEqual(result.copied, 2)
            self.assertFalse(staging.exists())
            self.assertEqual(result.bytes_copied, plan.required_bytes)

    def test_apply_requires_explicit_write_permission(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, _ = simple_plan(tmp)
            with self.assertRaises(StagingRefused):
                assemble(plan, tmp / "staging", dry_run=False)

    def test_blocked_plan_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, _ = simple_plan(tmp)
            plan.blockers.append(Blocker("target_collision", "synthetic"))
            with self.assertRaises(StagingRefused):
                assemble(
                    plan,
                    tmp / "staging",
                    dry_run=False,
                    allow_write=True,
                )

    def test_copies_are_independent_and_hashed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, expected = simple_plan(tmp)
            staging = tmp / "staging"
            result = assemble(
                plan, staging, dry_run=False, allow_write=True
            )
            self.assertEqual(result.copied, 2)
            for target, content in expected.items():
                staged = staging / target
                self.assertTrue(staged.is_file())
                self.assertEqual(staged.read_bytes(), content)
                source = tmp / "src" / target
                self.assertFalse(staged.samefile(source))
                # Mutating the staged copy must not touch the source.
                staged.write_bytes(b"changed")
                self.assertEqual(source.read_bytes(), content)
            self.assertTrue((staging / ".packaging-state.json").is_file())
            self.assertTrue((staging / "staging-manifest.json").is_file())

    def test_whole_bsa_is_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            data = bytes(range(256)) * 4
            source = write_file(tmp, "src/Morrowind.bsa", data)
            plan = StagingPlan(
                generated_at="2026-12-05T00:00:00Z",
                device_serial="TEST-SERIAL",
                entries=[
                    entry(
                        target="Morrowind.bsa",
                        source=source,
                        data=data,
                        role="container",
                        copy_mode="container-copy",
                    )
                ],
                required_bytes=len(data),
            )
            staging = tmp / "staging"
            assemble(plan, staging, dry_run=False, allow_write=True)
            self.assertEqual((staging / "Morrowind.bsa").read_bytes(), data)

    def test_interrupted_apply_resumes_and_skips_completed(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, expected = simple_plan(tmp)
            staging = tmp / "staging"
            with self.assertRaises(StagingInterrupted):
                assemble(
                    plan,
                    staging,
                    dry_run=False,
                    allow_write=True,
                    fail_after=1,
                )
            self.assertEqual(len(list(staging.glob("**/*"))), 3)  # state + 1 file
            result = assemble(plan, staging, dry_run=False, allow_write=True)
            self.assertEqual(result.skipped, 1)
            self.assertEqual(result.copied, 1)
            for target, content in expected.items():
                self.assertEqual((staging / target).read_bytes(), content)

    def test_source_hash_mismatch_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, _ = simple_plan(tmp)
            plan.entries[0] = replace(plan.entries[0], sha256="0" * 64)
            with self.assertRaises(StagingRefused):
                assemble(
                    plan, tmp / "staging", dry_run=False, allow_write=True
                )

    def test_non_empty_staging_without_state_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, _ = simple_plan(tmp)
            staging = tmp / "staging"
            staging.mkdir()
            (staging / "user-file").write_text("do not clobber")
            with self.assertRaises(StagingRefused):
                assemble(
                    plan, staging, dry_run=False, allow_write=True
                )

    def test_unsafe_output_path_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, _ = simple_plan(tmp)
            plan.entries[0] = replace(plan.entries[0], output_path="../escape.dds")
            with self.assertRaises(StagingRefused):
                assemble(
                    plan, tmp / "staging", dry_run=False, allow_write=True
                )

    def test_staging_free_space_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, _ = simple_plan(tmp)
            with self.assertRaises(StagingRefused):
                assemble(
                    plan,
                    tmp / "staging",
                    dry_run=False,
                    allow_write=True,
                    free_bytes=1,
                )

    def test_layer_prefixed_output_is_staged_under_its_layer(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            data = b"layered-bytes"
            source = write_file(tmp, "src/Textures/a.dds", data)
            plan = StagingPlan(
                generated_at="2026-12-05T00:00:00Z",
                device_serial="TEST-SERIAL",
                entries=[
                    entry(
                        target="mod-0000/Textures/a.dds",
                        source=source,
                        data=data,
                    )
                ],
                required_bytes=len(data),
            )
            staging = tmp / "staging"
            assemble(plan, staging, dry_run=False, allow_write=True)
            self.assertEqual(
                (staging / "mod-0000" / "Textures" / "a.dds").read_bytes(), data
            )
            self.assertFalse((staging / "Textures").exists())

    def test_staging_root_inside_repository_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, _ = simple_plan(tmp)
            repository = Path(__file__).resolve().parents[2]
            with self.assertRaises(StagingRefused):
                assemble(plan, repository / ".staging-should-not-exist", dry_run=True)

    def test_staging_path_length_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            plan, _ = simple_plan(tmp)
            with self.assertRaises(StagingRefused):
                assemble(
                    plan,
                    tmp / "staging",
                    dry_run=True,
                    max_path_length=10,
                )

    def test_transport_and_staging_assembler_never_create_links(self) -> None:
        source_root = (
            Path(__file__).resolve().parents[2]
            / "src"
            / "total_overhaul_mobile"
            / "packaging"
        )
        # The local finalizer intentionally hardlinks immutable verified textures;
        # the transfer path and mutable staging assembler never create links.
        # The transport backend is the only packaging module allowed to spawn a
        # process: it runs the user-supplied adb client directly, never a shell.
        process_modules = {"adb.py"}
        text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in source_root.glob("*.py")
            if path.name != "finalize.py"
        )
        self.assertNotIn("os.link(", text)
        self.assertNotIn("os.symlink(", text)
        for path in source_root.glob("*.py"):
            if path.name in {"finalize.py", *process_modules}:
                continue
            self.assertNotIn("subprocess", path.read_text(encoding="utf-8"))
        finalizer = (source_root / "finalize.py").read_text(encoding="utf-8")
        self.assertIn("os.link(", finalizer)
        self.assertNotIn("os.symlink(", finalizer)
        self.assertNotIn("subprocess", finalizer)


if __name__ == "__main__":
    unittest.main()
