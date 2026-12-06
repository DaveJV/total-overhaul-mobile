from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from transfer_fixtures import FakeDevice

from total_overhaul_mobile.packaging.adb import AdbRunner
from total_overhaul_mobile.packaging.devices import (
    DeviceError,
    connect,
    validate_host_port,
)


class HostPortValidationTests(unittest.TestCase):
    def test_explicit_addresses_are_accepted(self) -> None:
        for value in (
            "192.0.2.10:5555",
            "phone.local:37000",
            "[2001:db8::1]:5555",
        ):
            with self.subTest(value=value):
                self.assertEqual(validate_host_port(value), value)

    def test_unsafe_or_implicit_addresses_are_refused(self) -> None:
        for value in (
            "",
            "any",
            "host",
            "host:",
            ":5555",
            "host name:5555",
            "192.0.2.10:0",
            "192.0.2.10:70000",
            "192.0.2.10:5555;rm",
            "$(host):5555",
            "host:5555&",
            "http://host:5555",
            "host:5555\n",
        ):
            with self.subTest(value=value), self.assertRaises(DeviceError) as caught:
                validate_host_port(value)
            self.assertEqual(caught.exception.code, "device_missing")


class ConnectTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.device = FakeDevice.create(Path(self.temp.name) / "device")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_connect_runs_without_a_route_and_stores_nothing(self) -> None:
        runner = AdbRunner(self.device.command, env=self.device.environment())
        connect(runner, "192.0.2.10:5555")
        call = self.device.calls()[-1]
        self.assertEqual(call["argv"][-2:], ["connect", "192.0.2.10:5555"])
        self.assertEqual(call["route"], {"transport_id": None, "serial": None})
        self.assertIsNone(call["android_serial_env"])

    def test_connect_raises_adb_error_on_failure(self) -> None:
        self.device.update(connect_fail=True)
        runner = AdbRunner(self.device.command, env=self.device.environment())
        from total_overhaul_mobile.packaging.adb import AdbError

        with self.assertRaises(AdbError):
            connect(runner, "192.0.2.10:5555")


if __name__ == "__main__":
    unittest.main()
