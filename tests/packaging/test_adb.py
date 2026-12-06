from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from transfer_fixtures import FakeDevice

from total_overhaul_mobile.packaging.adb import (
    AdbError,
    AdbOutputTooLarge,
    AdbRunner,
    AdbTimeout,
    ArgvBudget,
    ArgvTooLong,
    collect_adb_info,
    device_shell_length,
    host_argv_length,
    require_minimum_version,
)


class RunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.root = Path(self._temp.name)
        self.device = FakeDevice.create(self.root / "device")

    def tearDown(self) -> None:
        self._temp.cleanup()

    def test_platform_tools_version_is_recorded(self) -> None:
        runner = AdbRunner(self.device.command, env=self.device.environment())
        info = collect_adb_info(runner)
        self.assertEqual(info.version, "37.0.3")
        require_minimum_version(info)

    def test_old_platform_tools_are_refused(self) -> None:
        self.device.update(adb_version="29.0.6")
        runner = AdbRunner(self.device.command, env=self.device.environment())
        info = collect_adb_info(runner)
        with self.assertRaises(AdbError):
            require_minimum_version(info)

    def test_unrouted_runner_only_discovers(self) -> None:
        runner = AdbRunner(self.device.command, env=self.device.environment())
        self.assertTrue(runner.run(["devices", "-l"]).ok)
        with self.assertRaises(AdbError):
            runner.run(["shell", "ls"])

    def test_android_serial_is_stripped_from_child_environment(self) -> None:
        runner = self.device.runner()
        with mock.patch.dict(os.environ, {"ANDROID_SERIAL": "implicit-device"}):
            runner.run(["shell", "getprop ro.serialno"])
        calls = self.device.calls()
        self.assertTrue(calls)
        self.assertIsNone(calls[-1]["android_serial_env"])

    def test_route_is_explicit_on_every_device_command(self) -> None:
        runner = self.device.runner(transport_id="2")
        runner.run(["shell", "getprop ro.serialno"])
        call = self.device.calls()[-1]
        self.assertEqual(call["argv"][:2], ["-t", "2"])

    def test_host_argv_boundary_is_exact(self) -> None:
        budget = ArgvBudget(host_chars=9_500, device_bytes=20_000)
        runner = AdbRunner(
            self.device.command,
            transport_id="1",
            budget=budget,
            env=self.device.environment(),
        )
        fixed = host_argv_length(tuple(runner.route_argv) + ("shell", ""))
        script = "a" * (budget.host_chars - fixed)
        self.assertEqual(
            host_argv_length(tuple(runner.route_argv) + ("shell", script)),
            budget.host_chars,
        )
        runner.check(["shell", script])
        with self.assertRaises(ArgvTooLong):
            runner.check(["shell", script + "a"])

    def test_device_shell_boundary_is_exact(self) -> None:
        budget = ArgvBudget(host_chars=30_000, device_bytes=1_000)
        runner = AdbRunner(
            self.device.command,
            transport_id="1",
            budget=budget,
            env=self.device.environment(),
        )
        script = "b" * 1_000
        self.assertEqual(device_shell_length(script), 1_000)
        runner.check(["shell", script])
        with self.assertRaises(ArgvTooLong):
            runner.check(["shell", script + "b"])

    def test_output_limit_is_enforced(self) -> None:
        runner = self.device.runner()
        with self.assertRaises(AdbOutputTooLarge):
            runner.run(["version"], max_output_bytes=4)

    def test_timeout_terminates_the_process(self) -> None:
        self.device.update(shell_sleep=5)
        runner = self.device.runner()
        with self.assertRaises(AdbTimeout):
            runner.run(["shell", "echo", ], timeout=0.2)


class LaunchFlagTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows process launch flags")
    def test_windowed_launch_hides_the_console_and_never_inherits_null_stdin(
        self,
    ) -> None:
        captured: list[dict[str, object]] = []

        class FakeProcess:
            pid = 4321
            returncode = 0

            def communicate(self, input=None, timeout=None):
                return b"", b""

            def poll(self):
                return 0

        def fake_popen(argv, **kwargs):
            captured.append(kwargs)
            return FakeProcess()

        runner = AdbRunner(
            ("adb",),
            transport_id="1",
            popen=fake_popen,  # type: ignore[arg-type]
            env={},
        )
        runner.run(["shell", "echo hi"])
        kwargs = captured[0]
        flags = int(kwargs["creationflags"])
        self.assertTrue(flags & subprocess.CREATE_NEW_PROCESS_GROUP)
        self.assertTrue(flags & subprocess.CREATE_NO_WINDOW)
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
