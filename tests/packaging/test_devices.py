from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from transfer_fixtures import (
    FakeDevice,
    PROPS,
    WSA_ANDROID_ID,
    WSA_ENDPOINT,
    WSA_KERNEL,
    WSA_PROPS,
    WSA_ROW,
    identity_for,
    rows_from_device,
)

from total_overhaul_mobile.packaging.devices import (
    DeviceError,
    WSA_TEST_ENDPOINT,
    device_identity,
    discover,
    group_by_identity,
    identity_duplicates,
    parse_devices,
    require_single_route,
    select,
    validate_route_serial,
    wsa_test_identity,
)


RAW = """List of devices attached
R5CT1234ABC\tdevice usb:1-1 product:e3q model:SM-S928B device:e3qx transport_id:1
192.0.2.10:5555\tdevice product:e3q model:SM-S928B device:e3qx transport_id:2
adb-R5CT1234ABC-xyz._adb-tls-connect._tcp.\tdevice product:e3q model:SM-S928B transport_id:3
192.0.2.11:5555\tunauthorized usb:1-2 transport_id:4
192.0.2.12:5555\toffline transport_id:5
synthetic-usb-unknown\tdevice transport_id:6
"""


class ParseTests(unittest.TestCase):
    def test_routes_are_classified_without_guessing(self) -> None:
        rows = parse_devices(RAW)
        by_serial = {row.adb_serial: row for row in rows}
        self.assertEqual(by_serial["R5CT1234ABC"].route, "usb")
        self.assertEqual(by_serial["192.0.2.10:5555"].route, "wireless")
        self.assertEqual(
            by_serial["adb-R5CT1234ABC-xyz._adb-tls-connect._tcp."].route,
            "wireless",
        )
        self.assertEqual(by_serial["synthetic-usb-unknown"].route, "unknown")
        self.assertEqual(by_serial["192.0.2.11:5555"].state, "unauthorized")
        self.assertEqual(by_serial["192.0.2.12:5555"].state, "offline")

    def test_malformed_row_is_refused(self) -> None:
        with self.assertRaises(DeviceError) as context:
            parse_devices("List of devices attached\nonlyone\n")
        self.assertEqual(context.exception.code, "device_listing_malformed")

    def test_mdns_serial_is_an_explicit_selector(self) -> None:
        value = "adb-R5CT1234ABC-xyz._adb-tls-connect._tcp."
        self.assertEqual(validate_route_serial(value), value)
        for invalid in ("", "any", "default", "*", "0", "a b"):
            with self.subTest(value=invalid), self.assertRaises(DeviceError):
                validate_route_serial(invalid)


class SelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = parse_devices(RAW)

    def test_selection_refusals_have_distinct_codes(self) -> None:
        cases = {
            "missing-device": "device_missing",
            "192.0.2.11:5555": "device_unauthorized",
            "192.0.2.12:5555": "device_offline",
            "synthetic-usb-unknown": "device_route_unknown",
        }
        for serial, code in cases.items():
            with self.subTest(serial=serial):
                with self.assertRaises(DeviceError) as context:
                    select(self.rows, serial=serial)
                self.assertEqual(context.exception.code, code)

    def test_no_default_selection(self) -> None:
        for value in ("any", "default", "*", ""):
            with self.subTest(value=value), self.assertRaises(DeviceError):
                select(self.rows, serial=value)

    def test_ambiguous_serial_is_refused(self) -> None:
        rows = parse_devices(
            "List of devices attached\n"
            "R5CT1234ABC\tdevice usb:1-1 transport_id:1\n"
            "R5CT1234ABC\tdevice usb:1-1 transport_id:1\n"
        )
        with self.assertRaises(DeviceError) as context:
            select(rows, serial="R5CT1234ABC")
        self.assertEqual(context.exception.code, "device_ambiguous")

    def test_selected_row_is_returned_verbatim(self) -> None:
        row = select(self.rows, serial="192.0.2.10:5555")
        self.assertEqual(row.transport_id, "2")
        self.assertEqual(row.route_args, ("-t", "2"))


class IdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.device = FakeDevice.create(self.root / "device")

    def tearDown(self) -> None:
        self._temp.cleanup()

    def test_identity_is_read_through_the_selected_route(self) -> None:
        runner = self.device.runner(transport_id="1")
        identity = device_identity(runner)
        self.assertEqual(identity.digest, identity_for().digest)
        self.assertEqual(identity.serialno, "R5CT1234ABC")

    def test_empty_serialno_is_refused(self) -> None:
        props = dict(self.device.load()["props"])
        props["ro.serialno"] = ""
        self.device.update(props=props)
        with self.assertRaises(DeviceError) as context:
            device_identity(self.device.runner(transport_id="1"))
        self.assertEqual(context.exception.code, "identity_serialno_unreadable")

    def test_identity_ignores_serial_and_transport(self) -> None:
        usb = device_identity(self.device.runner(transport_id="1"))
        wireless = device_identity(self.device.runner(transport_id="2"))
        self.assertEqual(usb.digest, wireless.digest)

    def test_duplicate_identity_routes_are_grouped_not_auto_selected(self) -> None:
        rows = rows_from_device(self.device)
        selected = select(rows, serial="R5CT1234ABC")
        identities = {
            "R5CT1234ABC": identity_for(),
            "192.0.2.10:5555": identity_for(),
        }
        groups = group_by_identity(rows, identities)
        self.assertEqual(len(groups[identity_for().digest]), 2)
        duplicates = identity_duplicates(rows, identities)
        self.assertEqual(len(duplicates), 1)
        others = require_single_route(rows, identities, selected=selected)
        self.assertEqual([row.adb_serial for row in others], ["192.0.2.10:5555"])

    def test_discover_uses_adb_devices(self) -> None:
        runner = self.device.runner()
        rows = discover(runner)
        self.assertEqual({row.adb_serial for row in rows}, {"R5CT1234ABC", "192.0.2.10:5555"})


class WsaIdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.device = FakeDevice.create(
            self.root / "wsa",
            rows=(WSA_ROW,),
            props=dict(WSA_PROPS),
            extra={"android_id": WSA_ANDROID_ID, "uname": WSA_KERNEL},
        )

    def tearDown(self) -> None:
        self._temp.cleanup()

    def identity(self, *, transport_id: str = "7"):
        self.assertEqual(WSA_ENDPOINT, WSA_TEST_ENDPOINT)
        return wsa_test_identity(
            self.device.runner(transport_id=transport_id), adb_serial=WSA_ENDPOINT
        )

    def test_verified_wsa_guest_derives_a_scoped_identity(self) -> None:
        identity = self.identity()
        self.assertTrue(identity.serialno.startswith("wsa-test:"))
        self.assertEqual(
            identity.fingerprint, WSA_PROPS["ro.build.fingerprint"]
        )
        self.assertNotIn(WSA_ANDROID_ID, identity.serialno)
        self.assertNotIn(WSA_ANDROID_ID, str(identity.to_json()))
        other = self.identity()
        self.assertEqual(identity.digest, other.digest)

    def test_non_loopback_endpoint_is_refused_before_any_read(self) -> None:
        self.device.reset_log()
        for serial in ("R5CT1234ABC", "192.0.2.10:5555", "localhost:58526"):
            with self.subTest(serial=serial):
                with self.assertRaises(DeviceError) as context:
                    wsa_test_identity(
                        self.device.runner(transport_id="7"), adb_serial=serial
                    )
                self.assertEqual(context.exception.code, "wsa_endpoint_required")
        self.assertEqual(self.device.calls(), [])

    def test_non_wsa_guest_is_refused(self) -> None:
        self.device.update(props=dict(PROPS))
        with self.assertRaises(DeviceError) as context:
            self.identity()
        self.assertEqual(context.exception.code, "wsa_identity_host_mismatch")

    def test_unverified_fingerprint_is_refused(self) -> None:
        props = dict(WSA_PROPS)
        props["ro.build.fingerprint"] = "samsung/e3q/e3qx:14/UP1A/eng:user/release-keys"
        self.device.update(props=props)
        with self.assertRaises(DeviceError) as context:
            self.identity()
        self.assertEqual(context.exception.code, "wsa_identity_fingerprint_mismatch")

    def test_non_wsa_kernel_is_refused(self) -> None:
        self.device.update(uname="6.1.0-synthetic")
        with self.assertRaises(DeviceError) as context:
            self.identity()
        self.assertEqual(context.exception.code, "wsa_identity_kernel_mismatch")

    def test_blank_or_invalid_guest_id_is_refused(self) -> None:
        for value in ("", "null", "unknown", "not-an-id", "0000000000000000"):
            with self.subTest(value=value):
                self.device.update(android_id=value)
                with self.assertRaises(DeviceError) as context:
                    self.identity()
                self.assertEqual(context.exception.code, "wsa_identity_id_unreadable")

    def test_changed_guest_id_changes_the_identity(self) -> None:
        first = self.identity()
        self.device.update(android_id="0123456789abcdef")
        second = self.identity()
        self.assertNotEqual(first.digest, second.digest)
        self.assertNotEqual(first.serialno, second.serialno)

    def test_reconnect_on_the_same_guest_keeps_the_identity(self) -> None:
        first = self.identity()
        state = self.device.load()
        state["rows"][0]["transport_id"] = "8"
        self.device.save(state)
        second = self.identity(transport_id="8")
        self.assertEqual(first.digest, second.digest)


if __name__ == "__main__":
    unittest.main()
