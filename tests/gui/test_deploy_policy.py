"""INT-B1: baseline (static-audit-inherent) deployment_blockers policy.

Focused tests for the section 3.1 amendment: device steps become reachable
when every deployment_blockers entry is one of the fixed, typed, always-
possible static-audit limitations (target filesystem unproven, runtime not
tested, source engine assumed, unscanned fallback archives with no detected
content failure) and the user has explicitly acknowledged them for the
current build and device. Any other blocker -- unrecognized, an actual
missing file, a blocked Lua/engine capability -- stays a hard stop exactly
as before this amendment.
"""

from __future__ import annotations

import unittest

from total_overhaul_mobile.gui import model


def _state(blockers):
    state = model.WizardState(workflow=model.WORKFLOW_USB)
    state.last_build_result = {"payload_digest": "abc123", "deployment_blockers": blockers}
    state.device_serial = "SERIAL1"
    state.device_identity_confirmed = True
    return state


BASELINE_ONLY = [
    {"code": "target_filesystem_unproven", "detail": "unproven", "samples": []},
    {
        "code": "compatibility_unresolved",
        "detail": "x",
        "samples": [
            "device_runtime: needs_device_test - GL extension string, shader "
            "compilation, thermals, frame time and app storage behaviour "
            "require a read-only runtime probe and explicit approval before "
            "any install or launch."
        ],
    },
    {
        "code": "compatibility_unresolved",
        "detail": "x",
        "samples": ["source_profile_assumed: openmw-0.52.0"],
    },
    {
        "code": "compatibility_unresolved",
        "detail": "x",
        "samples": ["archive_members_not_scanned: 1 configured archive(s)"],
    },
]


class BaselineClassificationTests(unittest.TestCase):
    def test_baseline_only_blockers_are_classified_baseline(self) -> None:
        self.assertTrue(model.baseline_deployment_blockers(BASELINE_ONLY))

    def test_unrecognized_sample_is_not_baseline(self) -> None:
        blockers = BASELINE_ONLY + [
            {
                "code": "compatibility_unresolved",
                "detail": "x",
                "samples": ["something_new_and_unexplained: blocked - unexpected"],
            }
        ]
        self.assertFalse(model.baseline_deployment_blockers(blockers))

    def test_missing_plugin_is_not_baseline(self) -> None:
        blockers = [
            {
                "code": "compatibility_missing",
                "detail": "required plugin has no compatibility verdict: 'Missing.esp'",
                "samples": ["Missing.esp"],
            }
        ]
        self.assertFalse(model.baseline_deployment_blockers(blockers))

    def test_blocked_lua_or_engine_capability_is_not_baseline(self) -> None:
        blockers = [
            {
                "code": "compatibility_unresolved",
                "detail": "x",
                "samples": ["saves: blocked - Source save format 0.52; target 0.51."],
            }
        ]
        self.assertFalse(model.baseline_deployment_blockers(blockers))

    def test_assumed_save_format_is_baseline(self) -> None:
        blockers = BASELINE_ONLY + [
            {
                "code": "compatibility_unresolved",
                "detail": "x",
                "samples": [
                    "save_format_assumed: source 0.52 (fixed PC profile assumption, "
                    "not detected); target 0.51; save transfer is out of scope for "
                    "this beta mod-only deployment, so this is not a detected "
                    "incompatibility"
                ],
            }
        ]
        self.assertTrue(model.baseline_deployment_blockers(blockers))

    def test_archive_entry_with_detected_content_failure_is_not_baseline(self) -> None:
        blockers = [
            {
                "code": "compatibility_unresolved",
                "detail": "x",
                "samples": ["archive_members_not_scanned: 1 configured archive(s)"],
            },
            {
                "code": "compatibility_unresolved",
                "detail": "x",
                "samples": ["1 content and 0 groundcover entries have no loose file."],
            },
        ]
        self.assertFalse(model.baseline_deployment_blockers(blockers))

    def test_no_blockers_is_trivially_baseline(self) -> None:
        self.assertTrue(model.baseline_deployment_blockers([]))


class DeviceStepsReachableTests(unittest.TestCase):
    def test_unreachable_until_baseline_acknowledged(self) -> None:
        state = _state(BASELINE_ONLY)
        self.assertFalse(state.device_steps_reachable())
        state.set_baseline_limitations_acknowledged(True)
        self.assertTrue(state.device_steps_reachable())

    def test_genuine_blocker_stays_unreachable_even_if_acknowledged(self) -> None:
        state = _state(
            BASELINE_ONLY
            + [
                {
                    "code": "compatibility_unresolved",
                    "detail": "x",
                    "samples": ["saves: blocked - Source save format 0.52; target 0.51."],
                }
            ]
        )
        state.set_baseline_limitations_acknowledged(True)
        self.assertFalse(state.device_steps_reachable())

    def test_acknowledgment_does_not_carry_to_a_different_build(self) -> None:
        state = _state(BASELINE_ONLY)
        state.set_baseline_limitations_acknowledged(True)
        self.assertTrue(state.device_steps_reachable())
        state.last_build_result = {"payload_digest": "different", "deployment_blockers": BASELINE_ONLY}
        self.assertFalse(state.baseline_limitations_acknowledged())
        self.assertFalse(state.device_steps_reachable())

    def test_acknowledgment_does_not_carry_to_a_different_device(self) -> None:
        state = _state(BASELINE_ONLY)
        state.set_baseline_limitations_acknowledged(True)
        self.assertTrue(state.device_steps_reachable())
        state.device_serial = "SERIAL2"
        self.assertFalse(state.baseline_limitations_acknowledged())
        self.assertFalse(state.device_steps_reachable())

    def test_step_device_validation_requires_acknowledgment(self) -> None:
        state = _state(BASELINE_ONLY)
        self.assertIn(
            "Acknowledge the static-audit limitations listed for this build "
            "before continuing (section 3.1).",
            state.validation_errors(model.STEP_DEVICE),
        )
        state.set_baseline_limitations_acknowledged(True)
        self.assertEqual(state.validation_errors(model.STEP_DEVICE), [])

    def test_result_step_is_valid_before_acknowledgment(self) -> None:
        # The acknowledgment lives on step 8, so step 7 must remain passable
        # for the user to enter device selection and see it. No circular gate.
        state = _state(BASELINE_ONLY)
        self.assertTrue(state.is_valid(model.STEP_RESULT))
        self.assertFalse(state.is_valid(model.STEP_DEVICE))
        state.set_baseline_limitations_acknowledged(True)
        self.assertTrue(state.is_valid(model.STEP_DEVICE))

    def test_device_step_refuses_non_baseline_even_after_acknowledgment(self) -> None:
        state = _state(
            [
                {
                    "code": "compatibility_not_verified",
                    "detail": (
                        "required plugin 'Missing.esp' has compatibility status "
                        "'blocked', not 'verified'"
                    ),
                    "samples": ["Missing.esp"],
                }
            ]
        )
        state.set_baseline_limitations_acknowledged(True)
        self.assertFalse(state.device_steps_reachable())
        errors = state.validation_errors(model.STEP_DEVICE)
        self.assertTrue(any("not static-audit limitations" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
