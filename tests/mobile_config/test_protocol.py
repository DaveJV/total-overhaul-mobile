from __future__ import annotations

import unittest

from total_overhaul_mobile.mobile_config.protocol import (
    PerformanceProtocol,
    frame_budget_ms,
    render_protocol_markdown,
)


class ProtocolTests(unittest.TestCase):
    def test_frame_budgets(self) -> None:
        self.assertAlmostEqual(frame_budget_ms("battery"), 1000 / 30, places=3)
        self.assertAlmostEqual(frame_budget_ms("balanced"), 1000 / 45, places=3)
        self.assertAlmostEqual(frame_budget_ms("quality"), 1000 / 60, places=3)

    def test_protocol_has_read_only_probes_and_scenarios(self) -> None:
        protocol = PerformanceProtocol(
            preset_key="balanced",
            serial="SERIAL",
            package="com.ast.openmw",
        )
        data = protocol.to_dict()
        commands = data["commands"]
        self.assertIn("thermalservice", commands["thermal"])
        self.assertIn("meminfo", commands["memory"])
        self.assertNotIn("install", " ".join(commands.values()).lower())
        self.assertTrue(data["scenarios"])
        self.assertIn("thermal_soak", {item["id"] for item in data["scenarios"]})
        self.assertTrue(data["stop_conditions"])

    def test_texture_tier_and_minimal_plan_are_protocol_only(self) -> None:
        protocol = PerformanceProtocol(
            preset_key="balanced",
            serial="SERIAL",
            package="com.ast.openmw",
        )
        data = protocol.to_dict()
        texture = data["texture_tier_plan"]
        self.assertEqual(texture["tier"], "1024")
        self.assertEqual(texture["mip_policy"], "reuse the mips already present in each DDS")
        self.assertIn("normal", texture["preserve"])
        self.assertIn("specular", texture["preserve"])

        minimal = data["minimal_runtime_test_plan"]
        self.assertTrue(minimal["not_deployment"])
        self.assertEqual(minimal["setup"]["base"][0], "Morrowind.esm")
        self.assertIn(
            "config_load_order",
            {check["id"] for check in minimal["exact_checks"]},
        )
        self.assertIn(
            "launcher_scripts_present",
            {check["id"] for check in minimal["exact_checks"]},
        )

    def test_markdown_contains_limits(self) -> None:
        protocol = PerformanceProtocol(
            preset_key="battery",
            serial="SERIAL",
            package="com.ast.openmw",
        )
        text = render_protocol_markdown(protocol)
        self.assertIn("protocol only", text)
        self.assertIn("thermal_soak", text)
        self.assertIn("No device run", text)
        self.assertIn("1024 texture tier", text)
        self.assertIn("Minimal runtime layer-order plan", text)
        self.assertIn("launcher-settings.omwscripts", text)

    def test_unknown_preset_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            frame_budget_ms("ultra")


if __name__ == "__main__":
    unittest.main()
