"""Synthetic ADB device and payload fixtures for transfer tests.

Everything here is generated in a temporary directory.  No real game data,
device, adb binary or network connection is used.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from total_overhaul_mobile.packaging.adb import AdbRunner
from total_overhaul_mobile.packaging.devices import DeviceIdentity, DeviceRow, parse_devices
from total_overhaul_mobile.packaging.transferplan import AuxiliaryFile, TransferEntry, build_transfer_plan

FAKE_ADB = Path(__file__).with_name("fake_adb") / "adb.py"
GAME_ROOT = "/storage/emulated/0/OpenMW"
TARGET_ROOT = f"{GAME_ROOT}/TotalOverhaul"
CONFIG_ROOT = "/storage/emulated/0/Android/data/org.openmw/config"

USB_ROW = {
    "serial": "R5CT1234ABC",
    "transport_id": "1",
    "state": "device",
    "usb": True,
    "product": "e3q",
    "model": "SM-S928B",
    "device": "e3qx",
}
WIRELESS_ROW = {
    "serial": "192.0.2.10:5555",
    "transport_id": "2",
    "state": "device",
    "usb": False,
    "product": "e3q",
    "model": "SM-S928B",
    "device": "e3qx",
}
PROPS = {
    "ro.serialno": "R5CT1234ABC",
    "ro.build.fingerprint": "samsung/e3q/e3qx:14/UP1A/eng:user/release-keys",
    "ro.product.model": "SM-S928B",
}

WSA_ENDPOINT = "127.0.0.1:58526"
WSA_ANDROID_ID = "f9dd41f9e930992a"
WSA_KERNEL = "5.15.104-windows-subsystem-for-android-20230927+"
WSA_ROW = {
    "serial": WSA_ENDPOINT,
    "transport_id": "7",
    "state": "device",
    "usb": False,
    "product": "windows_x86_64",
    "model": "Subsystem_for_Android_TM_",
    "device": "windows_x86_64",
}
WSA_PROPS = {
    "ro.serialno": "",
    "ro.build.fingerprint": (
        "Windows/windows_x86_64/windows_x86_64:13/"
        "TQ3A.230901.001/2407.40000.4.0:user/release-keys"
    ),
    "ro.product.brand": "Windows",
    "ro.product.model": "Subsystem for Android(TM)",
    "ro.product.name": "windows_x86_64",
}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class FakeDevice:
    """A state-file-backed fake adb plus its invocation log."""

    root: Path
    state_path: Path
    log_path: Path

    @classmethod
    def create(
        cls,
        root: Path,
        *,
        rows: Iterable[dict[str, Any]] = (USB_ROW, WIRELESS_ROW),
        props: dict[str, str] | None = None,
        dirs: Iterable[str] = (GAME_ROOT,),
        files: dict[str, bytes] | None = None,
        free_bytes: int = 1024 * 1024 * 1024,
        block_size: int = 4096,
        extra: dict[str, Any] | None = None,
    ) -> "FakeDevice":
        root.mkdir(parents=True, exist_ok=True)
        state_path = root / "device.json"
        log_path = root / "adb.log"
        device = cls(root=root, state_path=state_path, log_path=log_path)
        state: dict[str, Any] = {
            "rows": [dict(row) for row in rows],
            "props": dict(PROPS if props is None else props),
            "dirs": list(dirs),
            "files": {
                path: {"data": data.hex(), "size": len(data)}
                for path, data in (files or {}).items()
            },
            "free_bytes": free_bytes,
            "block_size": block_size,
            "fail_message": "device offline",
        }
        if extra:
            state.update(extra)
        device.save(state)
        device.log_path.write_text("", encoding="utf-8")
        return device

    @property
    def command(self) -> tuple[str, ...]:
        return (sys.executable, str(FAKE_ADB))

    def environment(self) -> dict[str, str]:
        return {
            "FAKE_ADB_STATE": str(self.state_path),
            "FAKE_ADB_LOG": str(self.log_path),
        }

    def runner(self, *, transport_id: str = "1", serial: str | None = None) -> AdbRunner:
        if serial is not None:
            return AdbRunner(self.command, adb_serial=serial, env=self.environment())
        return AdbRunner(self.command, transport_id=transport_id, env=self.environment())

    def load(self) -> dict[str, Any]:
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def save(self, state: dict[str, Any]) -> None:
        temp = self.state_path.with_suffix(".tmp")
        temp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temp, self.state_path)

    def update(self, **values: Any) -> None:
        state = self.load()
        state.update(values)
        self.save(state)

    def files(self) -> dict[str, bytes]:
        state = self.load()
        return {
            path: bytes.fromhex(record["data"])
            for path, record in state.get("files", {}).items()
        }

    def free_bytes(self) -> int:
        return int(self.load().get("free_bytes", 0))

    def calls(self) -> list[dict[str, Any]]:
        lines = self.log_path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def reset_log(self) -> None:
        self.log_path.write_text("", encoding="utf-8")

    def remote(self, relative: str, *, target: str = TARGET_ROOT) -> str:
        return f"{target}/{relative}"

    def row(self, serial: str) -> dict[str, Any]:
        for row in self.load()["rows"]:
            if row["serial"] == serial:
                return row
        raise KeyError(serial)


def identity_for(serialno: str = "R5CT1234ABC") -> DeviceIdentity:
    return DeviceIdentity.create(
        serialno,
        "samsung/e3q/e3qx:14/UP1A/eng:user/release-keys",
        "SM-S928B",
    )


def rows_from_device(device: FakeDevice) -> list[DeviceRow]:
    text = "\n".join(
        "\t".join(
            [
                row["serial"],
                row.get("state", "device"),
                f"product:{row.get('product', 'synthetic')}",
                f"model:{row.get('model', 'SM-S928B')}",
                f"device:{row.get('device', 'synthetic')}",
                f"transport_id:{row.get('transport_id', '0')}",
                *(["usb:1-1"] if row.get("usb") else []),
            ]
        )
        for row in device.load()["rows"]
    )
    return parse_devices("List of devices attached\n" + text)


def write_payload(
    root: Path, files: dict[str, bytes]
) -> dict[str, bytes]:
    for relative, data in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return dict(files)


def write_final_manifest(
    path: Path,
    files: dict[str, bytes],
    *,
    include_hashes: bool = True,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for relative in sorted(files):
            row = {
                "target_relative": relative,
                "bytes": len(files[relative]),
                "sha256": digest(files[relative]) if include_hashes else None,
                "asset_id": digest(relative.encode("utf-8"))[:16],
                "decision": "keep",
                "layer": 0,
                "override": False,
            }
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def entries_for(
    payload_root: Path, files: dict[str, bytes], *, hashes: bool = True
) -> list[TransferEntry]:
    return [
        TransferEntry(
            target_relative=relative,
            local_path=payload_root / relative,
            bytes=len(data),
            sha256=digest(data) if hashes else None,
        )
        for relative, data in sorted(files.items())
    ]


def plan_for(
    payload_root: Path, files: dict[str, bytes], *, hashes: bool = True
):
    return build_transfer_plan(entries_for(payload_root, files, hashes=hashes))


def aux_config(root: Path, name: str = "openmw.cfg") -> AuxiliaryFile:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    data = b"content=Morrowind.esm\n"
    path.write_bytes(data)
    return AuxiliaryFile(
        local_path=path,
        remote_path=f"{CONFIG_ROOT}/{name}",
        sha256=digest(data),
        role="config",
    )


def sample_files(count: int = 3) -> dict[str, bytes]:
    files = {}
    for index in range(count):
        directory = "Data Files" if index % 2 == 0 else "mod-0001"
        files[f"{directory}/file{index:03d}.bin"] = bytes(
            (index * 31 + position) % 256 for position in range(700 + index * 13)
        )
    return files
