"""AC4: equal transports and explicit selection, with fake adb output.

``packaging.devices.parse_devices`` and ``select`` are the real backend
functions; only the adb process itself is faked, as crafted ``adb devices -l``
text, matching how tests/packaging/test_devices.py already exercises them.
"""

from __future__ import annotations

import tkinter as tk
import unittest

from total_overhaul_mobile.gui import model, validate
from total_overhaul_mobile.gui.views import DeviceView
from total_overhaul_mobile.packaging.devices import DeviceError, parse_devices, select

FAKE_ADB_DEVICES = """List of devices attached
R5CT1234ABC\tdevice usb:1-1 product:e3q model:SM-S928B device:e3qx transport_id:1
192.0.2.10:5555\tdevice product:e3q model:SM-S928B device:e3qx transport_id:2
192.0.2.11:5555\tunauthorized usb:1-2 transport_id:4
192.0.2.12:5555\toffline transport_id:5
"""

SINGLE_USB_DEVICE = """List of devices attached
R5CT1234ABC\tdevice usb:1-1 product:e3q model:SM-S928B device:e3qx transport_id:1
"""


def _try_tk() -> tk.Tk | None:
    try:
        root = tk.Tk()
        root.withdraw()
        return root
    except tk.TclError:
        return None


class EqualTransportTests(unittest.TestCase):
    """USB and wireless rows drive the identical step sequence and the same
    backend call shape (``parse_devices`` -> ``select`` -> explicit serial)."""

    def test_usb_and_wireless_rows_select_through_the_same_calls(self) -> None:
        rows = parse_devices(FAKE_ADB_DEVICES)
        usb_row = select(rows, serial="R5CT1234ABC")
        wireless_row = select(rows, serial="192.0.2.10:5555")
        self.assertEqual(usb_row.route, "usb")
        self.assertEqual(wireless_row.route, "wireless")

        usb_state = model.WizardState(workflow=model.WORKFLOW_USB)
        wireless_state = model.WizardState(workflow=model.WORKFLOW_WIRELESS)
        usb_state.last_build_result = {"deployment_blockers": []}
        wireless_state.last_build_result = {"deployment_blockers": []}
        self.assertTrue(usb_state.device_steps_reachable())
        self.assertTrue(wireless_state.device_steps_reachable())

        usb_state.device_serial = usb_row.adb_serial
        wireless_state.device_serial = wireless_row.adb_serial
        self.assertEqual(usb_state.validation_errors(model.STEP_DEVICE), wireless_state.validation_errors(model.STEP_DEVICE))

    def test_single_device_is_not_preselected(self) -> None:
        rows = parse_devices(SINGLE_USB_DEVICE)
        self.assertEqual(len(rows), 1)
        root = _try_tk()
        if root is None:
            self.skipTest("no display available for a real Tk widget")
        try:
            state = model.WizardState()
            view = DeviceView(root, state, lambda: None)
            view.set_rows(rows)
            self.assertEqual(view.var.get(), "")
            self.assertIsNone(state.device_serial)
        finally:
            root.destroy()

    def test_unauthorized_and_offline_rows_are_not_selectable(self) -> None:
        rows = parse_devices(FAKE_ADB_DEVICES)
        by_serial = {row.adb_serial: row for row in rows}
        unauthorized_ok, unauthorized_reason = validate.device_selectable(by_serial["192.0.2.11:5555"])
        offline_ok, offline_reason = validate.device_selectable(by_serial["192.0.2.12:5555"])
        usb_ok, usb_reason = validate.device_selectable(by_serial["R5CT1234ABC"])
        self.assertFalse(unauthorized_ok)
        self.assertIn("unauthorized", unauthorized_reason)
        self.assertFalse(offline_ok)
        self.assertIn("offline", offline_reason)
        self.assertTrue(usb_ok)
        self.assertIsNone(usb_reason)

        with self.assertRaises(DeviceError):
            select(rows, serial="192.0.2.11:5555")
        with self.assertRaises(DeviceError):
            select(rows, serial="192.0.2.12:5555")

    def test_transport_mismatch_is_refused(self) -> None:
        rows = parse_devices(FAKE_ADB_DEVICES)
        usb_row = next(row for row in rows if row.adb_serial == "R5CT1234ABC")
        errors = validate.transport_mismatch_errors(usb_row, "wireless")
        self.assertTrue(any("transport_mismatch" in e for e in errors))
        self.assertEqual(validate.transport_mismatch_errors(usb_row, "usb"), [])

    def test_device_view_refuses_a_transport_mismatched_selection(self) -> None:
        rows = parse_devices(FAKE_ADB_DEVICES)
        root = _try_tk()
        if root is None:
            self.skipTest("no display available for a real Tk widget")
        try:
            state = model.WizardState(device_transport="wireless")
            view = DeviceView(root, state, lambda: None)
            view.set_rows(rows)
            view.var.set("R5CT1234ABC")
            view._selected()
            self.assertIsNone(state.device_serial)
            self.assertTrue(any("transport_mismatch" in w for w in state.warnings))
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
