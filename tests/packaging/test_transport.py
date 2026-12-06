from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from transfer_fixtures import (
    GAME_ROOT,
    TARGET_ROOT,
    FakeDevice,
    rows_from_device,
    write_payload,
)

from total_overhaul_mobile.packaging.adb import AdbRunner, host_argv_length
from total_overhaul_mobile.packaging.devices import select
from total_overhaul_mobile.packaging.transport import (
    Capabilities,
    Transport,
    TransferRefused,
    validate_target_under_game_root,
)


def build(files: dict[str, bytes], *, target: str = TARGET_ROOT):
    temp = tempfile.TemporaryDirectory()
    root = Path(temp.name)
    device = FakeDevice.create(
        root / "device", dirs=[GAME_ROOT, TARGET_ROOT, f"{GAME_ROOT}/Other"]
    )
    payload = root / "payload"
    write_payload(payload, files)
    return temp, root, device, payload


class TransportTests(unittest.TestCase):
    def _transport(self, device: FakeDevice, *, budget=None) -> Transport:
        row = select(rows_from_device(device), serial="R5CT1234ABC")
        runner = device.runner(transport_id=row.transport_id)
        if budget is not None:
            runner = AdbRunner(
                device.command,
                transport_id=row.transport_id,
                budget=budget,
                env=device.environment(),
            )
        return Transport(runner, row, TARGET_ROOT)

    def test_roundtrip_with_spaces_and_unicode(self) -> None:
        files = {
            "Data Files/Ünïcode folder/naïve файл.txt": "héllo".encode("utf-8"),
            "mod-0001/spaced name.bin": bytes(range(64)),
        }
        temp, root, device, payload = build(files)
        self.addCleanup(temp.cleanup)
        transport = self._transport(device)
        transport.ensure_dirs([transport.remote_path("Data Files/Ünïcode folder")])
        transport.ensure_dirs([transport.remote_path("mod-0001")])
        transport.push(
            [payload / "Data Files/Ünïcode folder/naïve файл.txt"],
            transport.remote_path("Data Files/Ünïcode folder"),
        )
        transport.push(
            [payload / "mod-0001/spaced name.bin"], transport.remote_path("mod-0001")
        )
        listed = transport.list_files(TARGET_ROOT, expected_files=2)
        expected = {transport.remote_path(relative) for relative in files}
        self.assertEqual(set(listed), expected)
        sizes = transport.stat_sizes(listed)
        for relative, data in files.items():
            self.assertEqual(sizes[transport.remote_path(relative)], len(data))
        hashes = transport.sha256_many(listed)
        for relative, data in files.items():
            self.assertEqual(
                hashes[transport.remote_path(relative)],
                __import__("hashlib").sha256(data).hexdigest(),
            )
        pulled = root / "pulled.bin"
        transport.pull(transport.remote_path("mod-0001/spaced name.bin"), pulled)
        self.assertEqual(pulled.read_bytes(), files["mod-0001/spaced name.bin"])

    def test_read_file_uses_raw_exec_out(self) -> None:
        data = b'{\n  "schema": "example"\n}\n'
        temp, root, device, payload = build({"config dir/a b.json": data})
        self.addCleanup(temp.cleanup)
        transport = self._transport(device)
        transport.ensure_dirs([transport.remote_path("config dir")])
        transport.push(
            [payload / "config dir/a b.json"], transport.remote_path("config dir")
        )
        device.reset_log()
        remote = transport.remote_path("config dir/a b.json")
        self.assertEqual(transport.read_file(remote), data)
        self.assertTrue(
            any(
                call["argv"][:1] == ["-t"] and "exec-out" in call["argv"]
                for call in device.calls()
            )
        )

    def test_outside_target_is_refused(self) -> None:
        temp, root, device, payload = build({"a.bin": b"a"})
        self.addCleanup(temp.cleanup)
        transport = self._transport(device)
        with self.assertRaises(TransferRefused):
            transport.push([payload / "a.bin"], f"{GAME_ROOT}/Other")
        with self.assertRaises(TransferRefused):
            transport.delete_many([f"{GAME_ROOT}/Other/a.bin"])
        with self.assertRaises(TransferRefused):
            transport.mkdir(f"{GAME_ROOT}/Other/new")
        with self.assertRaises(TransferRefused):
            transport.remote_path("../escape.bin")

    def test_absolute_remote_path_limit(self) -> None:
        temp, root, device, payload = build({"a.bin": b"a"})
        self.addCleanup(temp.cleanup)
        transport = self._transport(device)
        relative = "/".join(["a" * 253 for _ in range(16)])
        with self.assertRaises(TransferRefused) as context:
            transport.remote_path(relative)
        self.assertEqual(context.exception.code, "remote_path_too_long")

    def test_target_must_be_below_game_root(self) -> None:
        with self.assertRaises(TransferRefused):
            validate_target_under_game_root(GAME_ROOT, GAME_ROOT)
        with self.assertRaises(TransferRefused):
            validate_target_under_game_root("/storage/emulated/0/Elsewhere", GAME_ROOT)

    def test_push_chunks_under_the_host_argv_budget(self) -> None:
        files = {
            f"Data Files/{'n' * 90}{index}.bin": b"x" * 10 for index in range(8)
        }
        temp, root, device, payload = build(files)
        self.addCleanup(temp.cleanup)
        from total_overhaul_mobile.packaging.adb import ArgvBudget

        budget = ArgvBudget(host_chars=1_000, device_bytes=4_096)
        transport = self._transport(device, budget=budget)
        transport.ensure_dirs([transport.remote_path("Data Files")])
        transport.push(
            [payload / relative for relative in files], transport.remote_path("Data Files")
        )
        pushes = [
            call for call in device.calls() if call["argv"][:1] == ["-t"] and "push" in call["argv"]
        ]
        self.assertGreater(len(pushes), 1)
        for call in pushes:
            self.assertLessEqual(host_argv_length(call["argv"]), budget.host_chars)
        self.assertEqual(len(device.files()), len(files))

    def test_file_lists_go_through_stdin(self) -> None:
        files = {f"mod-0001/f{index:03d}.bin": b"y" for index in range(40)}
        temp, root, device, payload = build(files)
        self.addCleanup(temp.cleanup)
        transport = self._transport(device)
        transport.ensure_dirs([transport.remote_path("mod-0001")])
        transport.push(
            [payload / relative for relative in files], transport.remote_path("mod-0001")
        )
        device.reset_log()
        paths = [transport.remote_path(relative) for relative in files]
        transport.stat_sizes(paths)
        calls = device.calls()
        self.assertTrue(calls)
        for call in calls:
            if "xargs" in call.get("script", ""):
                self.assertGreater(call["stdin_bytes"], 0)
                self.assertNotIn(paths[0], call["argv"])

    def test_free_space_and_probe(self) -> None:
        temp, root, device, payload = build({"a.bin": b"a"})
        self.addCleanup(temp.cleanup)
        device.update(free_bytes=123 * 4096)
        transport = self._transport(device)
        self.assertEqual(transport.free_bytes(GAME_ROOT), 123 * 4096)
        capabilities = transport.probe(probe_dir=GAME_ROOT)
        self.assertIsInstance(capabilities, Capabilities)
        self.assertTrue(capabilities.stat_size)
        self.assertTrue(capabilities.find_print0)
        self.assertTrue(capabilities.xargs)
        self.assertTrue(capabilities.sha256sum)
        self.assertEqual(capabilities.missing(require_hash=True), [])

    def test_missing_toolbox_blocks_hashes(self) -> None:
        temp, root, device, payload = build({"a.bin": b"a"})
        self.addCleanup(temp.cleanup)
        transport = self._transport(device)
        caps = Capabilities(
            stat_size=True, stat_filesystem=True, find_print0=True, xargs=True, sha256sum=False
        )
        transport._capabilities = caps
        with self.assertRaises(TransferRefused) as context:
            transport.capabilities(require_hash=True)
        self.assertEqual(context.exception.code, "device_toolbox_incomplete")

    def test_listing_record_cap(self) -> None:
        files = {f"mod-0001/f{index}.bin": b"z" for index in range(3)}
        temp, root, device, payload = build(files)
        self.addCleanup(temp.cleanup)
        transport = self._transport(device)
        transport.ensure_dirs([transport.remote_path("mod-0001")])
        transport.push(
            [payload / relative for relative in files], transport.remote_path("mod-0001")
        )
        with self.assertRaises(TransferRefused) as context:
            transport.list_files(TARGET_ROOT, max_records=1)
        self.assertEqual(context.exception.code, "remote_listing_too_large")

    def test_route_mismatch_is_refused(self) -> None:
        temp, root, device, payload = build({"a.bin": b"a"})
        self.addCleanup(temp.cleanup)
        row = select(rows_from_device(device), serial="R5CT1234ABC")
        with self.assertRaises(TransferRefused) as context:
            Transport(device.runner(transport_id="2"), row, TARGET_ROOT)
        self.assertEqual(context.exception.code, "route_mismatch")

    def test_delete_many_removes_only_listed_files(self) -> None:
        files = {"mod-0001/a.bin": b"a", "mod-0001/b.bin": b"b"}
        temp, root, device, payload = build(files)
        self.addCleanup(temp.cleanup)
        transport = self._transport(device)
        transport.ensure_dirs([transport.remote_path("mod-0001")])
        transport.push(
            [payload / relative for relative in files], transport.remote_path("mod-0001")
        )
        transport.delete_many([transport.remote_path("mod-0001/a.bin")])
        remaining = set(device.files())
        self.assertEqual(remaining, {transport.remote_path("mod-0001/b.bin")})


if __name__ == "__main__":
    unittest.main()
