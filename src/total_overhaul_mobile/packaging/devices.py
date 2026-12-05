"""Device discovery, explicit selection and identity.

Route selection is always the user's.  Discovery may report several rows for
the same physical device (USB plus wireless debugging, or two wireless ports)
and this module groups them by identity, but ``select`` only ever returns the
row the caller named.  An adb serial or ``ip:port`` is routing information, not
identity: identity comes from device properties read through the shell.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Iterable

from .adb import AdbError, AdbRunner, Completed

ROUTE_USB = "usb"
ROUTE_WIRELESS = "wireless"
ROUTE_UNKNOWN = "unknown"

STATE_DEVICE = "device"
STATE_UNAUTHORIZED = "unauthorized"
STATE_OFFLINE = "offline"

_WIRELESS_SERIAL = re.compile(r"^\[?[0-9A-Fa-f:.]+\]?:\d+$")
_MDNS_CONNECT = "._adb-tls-connect._tcp"
_MAX_ROW_BYTES = 16 * 1024
_MAX_ROWS = 4096
_IDENTITY_VALUE_LIMIT = 1024


class DeviceError(RuntimeError):
    """A device could not be discovered, selected or identified."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DeviceRow:
    adb_serial: str
    transport_id: str
    state: str
    route: str
    product: str = ""
    model: str = ""
    device: str = ""
    raw: str = ""

    @property
    def route_args(self) -> tuple[str, ...]:
        if self.transport_id:
            return ("-t", self.transport_id)
        return ("-s", self.adb_serial)

    def to_json(self) -> dict[str, str]:
        return {
            "adb_serial": self.adb_serial,
            "transport_id": self.transport_id,
            "state": self.state,
            "route": self.route,
            "product": self.product,
            "model": self.model,
            "device": self.device,
        }


@dataclass(frozen=True)
class DeviceIdentity:
    serialno: str
    fingerprint: str
    model: str
    digest: str

    @classmethod
    def create(cls, serialno: str, fingerprint: str, model: str) -> "DeviceIdentity":
        payload = json.dumps(
            {"serialno": serialno, "fingerprint": fingerprint, "model": model},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
        return cls(
            serialno=serialno,
            fingerprint=fingerprint,
            model=model,
            digest=hashlib.sha256(payload).hexdigest(),
        )

    def to_json(self) -> dict[str, str]:
        return {
            "serialno": self.serialno,
            "fingerprint": self.fingerprint,
            "model": self.model,
            "digest": self.digest,
        }


def validate_route_serial(serial: str) -> str:
    """Reject convenience values and whitespace; keep mDNS and host:port forms."""
    if not serial or not serial.strip():
        raise DeviceError("device_missing", "an explicit adb serial is required")
    cleaned = serial.strip()
    if cleaned.lower() in {"any", "default", "auto", "*", "0"}:
        raise DeviceError("device_missing", f"{serial!r} is not an explicit device")
    if any(char.isspace() for char in cleaned):
        raise DeviceError("device_missing", f"{serial!r} contains whitespace")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in cleaned):
        raise DeviceError("device_missing", f"{serial!r} contains a control character")
    return cleaned


def route_for(serial: str, fields: dict[str, str]) -> str:
    if "usb" in fields:
        return ROUTE_USB
    if _WIRELESS_SERIAL.match(serial) or _MDNS_CONNECT in serial:
        return ROUTE_WIRELESS
    return ROUTE_UNKNOWN


def parse_devices(text: str) -> list[DeviceRow]:
    """Parse ``adb devices -l`` output with per-row bounds."""
    rows: list[DeviceRow] = []
    for raw_line in text.splitlines():
        if len(raw_line.encode("utf-8", "surrogatepass")) > _MAX_ROW_BYTES:
            raise DeviceError("device_listing_malformed", "device row is too long")
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("*"):
            continue
        tokens = line.split()
        if len(tokens) < 2:
            raise DeviceError(
                "device_listing_malformed", f"unparsable device row: {raw_line!r}"
            )
        serial, state = tokens[0], tokens[1]
        fields: dict[str, str] = {}
        for token in tokens[2:]:
            key, separator, value = token.partition(":")
            if separator:
                fields[key] = value
        rows.append(
            DeviceRow(
                adb_serial=serial,
                transport_id=fields.get("transport_id", ""),
                state=state.lower(),
                route=route_for(serial, fields),
                product=fields.get("product", ""),
                model=fields.get("model", ""),
                device=fields.get("device", ""),
                raw=raw_line,
            )
        )
        if len(rows) > _MAX_ROWS:
            raise DeviceError(
                "device_listing_too_large", "device list exceeds the record cap"
            )
    return rows


def discover(runner: AdbRunner) -> list[DeviceRow]:
    completed = runner.run(["devices", "-l"], timeout=30, max_output_bytes=1024 * 1024)
    if not completed.ok:
        raise DeviceError(
            "adb_unavailable",
            f"adb devices failed: {completed.error_text() or completed.returncode}",
        )
    return parse_devices(completed.text())


def select(rows: Iterable[DeviceRow], *, serial: str) -> DeviceRow:
    """Return the row the caller named, or refuse with a distinct code."""
    wanted = validate_route_serial(serial)
    matches = [row for row in rows if row.adb_serial == wanted]
    if not matches:
        raise DeviceError("device_missing", f"no device with adb serial {wanted!r}")
    if len(matches) > 1:
        raise DeviceError(
            "device_ambiguous",
            f"adb serial {wanted!r} appears {len(matches)} times; reconnect one route",
        )
    row = matches[0]
    if row.state == STATE_UNAUTHORIZED:
        raise DeviceError(
            "device_unauthorized",
            f"{wanted!r} is unauthorized; approve the USB debugging prompt",
        )
    if row.state == STATE_OFFLINE:
        raise DeviceError("device_offline", f"{wanted!r} is offline")
    if row.state != STATE_DEVICE:
        raise DeviceError(
            "device_state", f"{wanted!r} is in state {row.state!r}"
        )
    if row.route == ROUTE_UNKNOWN:
        raise DeviceError(
            "device_route_unknown",
            f"{wanted!r} is neither a USB nor a wireless debugging route",
        )
    return row


def _prop(runner: AdbRunner, name: str, *, timeout: float = 30.0) -> str:
    completed: Completed = runner.run(
        ["shell", f"getprop {name}"],
        timeout=timeout,
        max_output_bytes=_IDENTITY_VALUE_LIMIT + 512,
    )
    if not completed.ok:
        raise DeviceError(
            "identity_unreadable",
            f"getprop {name} failed: {completed.error_text() or completed.returncode}",
        )
    value = completed.text().strip()
    if len(value.encode("utf-8", "surrogatepass")) > _IDENTITY_VALUE_LIMIT:
        raise DeviceError("identity_unreadable", f"getprop {name} is too long")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in value):
        raise DeviceError(
            "identity_unreadable", f"getprop {name} contains a control character"
        )
    return value


def device_identity(runner: AdbRunner) -> DeviceIdentity:
    """Read the stable identity properties; refuse when serialno is unreadable."""
    serialno = _prop(runner, "ro.serialno")
    fingerprint = _prop(runner, "ro.build.fingerprint")
    model = _prop(runner, "ro.product.model")
    if not serialno:
        raise DeviceError(
            "identity_serialno_unreadable",
            "ro.serialno is empty; wireless resume cannot be keyed safely",
        )
    return DeviceIdentity.create(serialno, fingerprint, model)


def group_by_identity(
    rows: Iterable[DeviceRow], identities: dict[str, DeviceIdentity]
) -> dict[str, list[DeviceRow]]:
    """Group rows by identity digest using a pre-resolved identity per serial."""
    groups: dict[str, list[DeviceRow]] = {}
    for row in rows:
        identity = identities.get(row.adb_serial)
        if identity is None:
            continue
        groups.setdefault(identity.digest, []).append(row)
    return groups


def identity_duplicates(
    rows: Iterable[DeviceRow], identities: dict[str, DeviceIdentity]
) -> list[list[DeviceRow]]:
    return [group for group in group_by_identity(rows, identities).values() if len(group) > 1]


def require_single_route(
    rows: Iterable[DeviceRow],
    identities: dict[str, DeviceIdentity],
    *,
    selected: DeviceRow,
) -> list[DeviceRow]:
    """Report other rows with the selected identity; never switch to them."""
    identity = identities.get(selected.adb_serial)
    if identity is None:
        return []
    return [
        row
        for row in rows
        if row.adb_serial != selected.adb_serial
        and identities.get(row.adb_serial) is not None
        and identities[row.adb_serial].digest == identity.digest
    ]


def adb_failure(completed: Completed, action: str) -> AdbError:
    return AdbError(
        f"{action} failed ({completed.returncode}): "
        f"{completed.error_text() or completed.text().strip()}"
    )
