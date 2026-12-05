from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from packaging.hashing import sha256_file
from packaging.transport import (
    MockAdbTransport,
    ResumableTransfer,
    TransferFile,
    TransferRefused,
    TransportError,
    TransportInterrupted,
    open_transport,
    validate_serial,
)

SERIAL = "192.0.2.10:5555"
SCOPE = "/storage/emulated/0/OpenMW"


def transfer_file(root: Path, name: str, size: int = 1000) -> TransferFile:
    data = bytes((index * 7) % 256 for index in range(size))
    path = root / "local" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return TransferFile(
        local_path=path,
        remote_relative=f"Textures/{name}",
        size=size,
        sha256=sha256_file(path),
    )


class SelectorTests(unittest.TestCase):
    def test_explicit_serial_required(self) -> None:
        for value in ("", "any", "default", "a b"):
            with self.subTest(value=value), self.assertRaises(TransferRefused):
                validate_serial(value)
        self.assertEqual(validate_serial(SERIAL), SERIAL)

    def test_real_transport_is_refused(self) -> None:
        with self.assertRaises(TransferRefused):
            open_transport(SERIAL)

    def test_mock_transport_requires_scope(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            transport = open_transport(SERIAL, mock_root=temp, capacity_bytes=10_000)
            self.assertIsInstance(transport, MockAdbTransport)

    def test_transfer_requires_configured_game_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            transport = open_transport(SERIAL, mock_root=temp, capacity_bytes=10_000)
            with self.assertRaises(TransferRefused):
                ResumableTransfer(transport, Path(temp) / "journal.json", SCOPE)

    def test_transfer_scope_must_equal_configured_game_root(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            transport = open_transport(SERIAL, mock_root=temp, capacity_bytes=10_000)
            with self.assertRaises(TransferRefused):
                ResumableTransfer(
                    transport,
                    Path(temp) / "journal.json",
                    SCOPE,
                    game_root="/storage/emulated/0/OtherGame",
                )

    def test_configured_game_root_is_normalized(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            transport = open_transport(SERIAL, mock_root=temp, capacity_bytes=10_000)
            transfer = ResumableTransfer(
                transport,
                Path(temp) / "journal.json",
                SCOPE + "/",
                game_root=SCOPE,
            )
            self.assertEqual(transfer.scope, SCOPE)
            self.assertEqual(transfer.game_root, SCOPE)


class TransferTests(unittest.TestCase):
    def _transfer(self, tmp: Path, capacity: int = 100_000) -> ResumableTransfer:
        transport = open_transport(SERIAL, mock_root=tmp / "device", capacity_bytes=capacity)
        return ResumableTransfer(
            transport,
            tmp / "journal.json",
            SCOPE,
            game_root=SCOPE,
            chunk_size=256,
        )

    def test_full_push_and_readback(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            item = transfer_file(tmp, "a.bin")
            transfer = self._transfer(tmp)
            result = transfer.push([item])
            self.assertEqual(len(result.completed), 1)
            self.assertEqual(result.bytes_pushed, item.size)
            with open(item.local_path, "rb") as stream:
                expected = stream.read()
            remote = tmp / "device" / SCOPE.lstrip("/") / item.remote_relative
            self.assertEqual(remote.read_bytes(), expected)

    def test_completed_file_is_skipped_on_resume(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            item = transfer_file(tmp, "a.bin")
            transfer = self._transfer(tmp)
            transfer.push([item])
            second = transfer.push([item])
            self.assertEqual(second.skipped, [f"{SCOPE}/Textures/a.bin"])
            self.assertEqual(second.bytes_pushed, 0)

    def test_interruption_then_resume(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            item = transfer_file(tmp, "a.bin")
            transfer = self._transfer(tmp)
            transfer.transport.fail_after_bytes = 300
            with self.assertRaises(TransportInterrupted):
                transfer.push([item])
            journal = json.loads((tmp / "journal.json").read_text(encoding="utf-8"))
            remote_key = f"{SCOPE}/Textures/a.bin"
            self.assertFalse(journal["files"][remote_key]["completed"])
            first_bytes = transfer.transport.stat_size(remote_key)
            self.assertGreater(first_bytes, 0)
            transfer.transport.fail_after_bytes = None
            result = transfer.push([item])
            self.assertEqual(len(result.completed), 1)
            self.assertLess(result.bytes_pushed, item.size)
            self.assertEqual(
                transfer.transport.sha256(remote_key).lower(), item.sha256.lower()
            )

    def test_unowned_partial_file_is_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            item = transfer_file(tmp, "a.bin")
            transfer = self._transfer(tmp)
            remote = tmp / "device" / SCOPE.lstrip("/") / item.remote_relative
            remote.parent.mkdir(parents=True, exist_ok=True)
            remote.write_bytes(b"someone-elses-data")
            with self.assertRaises(TransferRefused):
                transfer.push([item])
            self.assertEqual(remote.read_bytes(), b"someone-elses-data")

    def test_owned_partial_with_wrong_prefix_restarts(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            item = transfer_file(tmp, "a.bin")
            transfer = self._transfer(tmp)
            transfer.transport.fail_after_bytes = 300
            with self.assertRaises(TransportInterrupted):
                transfer.push([item])
            remote_key = f"{SCOPE}/Textures/a.bin"
            remote = tmp / "device" / SCOPE.lstrip("/") / item.remote_relative
            partial_size = remote.stat().st_size
            remote.write_bytes(b"\x00" * partial_size)
            transfer.transport.fail_after_bytes = None
            result = transfer.push([item])
            self.assertEqual(len(result.completed), 1)
            self.assertEqual(
                transfer.transport.sha256(remote_key).lower(), item.sha256.lower()
            )

    def test_scope_escape_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            transfer = self._transfer(tmp)
            item = TransferFile(
                local_path=transfer_file(tmp, "a.bin").local_path,
                remote_relative="../escape.bin",
                size=1000,
                sha256="0" * 64,
            )
            with self.assertRaises(TransferRefused):
                transfer.push([item])

    def test_insufficient_device_space_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            item = transfer_file(tmp, "a.bin", size=1000)
            transfer = self._transfer(tmp, capacity=500)
            with self.assertRaises(TransferRefused):
                transfer.push([item])

    def test_readback_mismatch_is_detected_and_not_marked_complete(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            item = transfer_file(tmp, "a.bin")
            transfer = self._transfer(tmp)
            original = transfer.transport.sha256
            transfer.transport.sha256 = lambda remote: "0" * 64  # type: ignore[method-assign]
            with self.assertRaises(TransportError):
                transfer.push([item])
            journal = json.loads((tmp / "journal.json").read_text(encoding="utf-8"))
            remote_key = f"{SCOPE}/Textures/a.bin"
            self.assertFalse(journal["files"][remote_key]["completed"])
            transfer.transport.sha256 = original  # type: ignore[method-assign]
            result = transfer.push([item])
            self.assertEqual(len(result.completed), 1)

    def test_journal_for_another_device_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tmp = Path(temp)
            item = transfer_file(tmp, "a.bin")
            transfer = self._transfer(tmp)
            (tmp / "journal.json").write_text(
                json.dumps(
                    {
                        "schema": "packaging-transfer-1",
                        "serial": "OTHER",
                        "scope": SCOPE,
                        "files": {},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(TransferRefused):
                transfer.push([item])


if __name__ == "__main__":
    unittest.main()
