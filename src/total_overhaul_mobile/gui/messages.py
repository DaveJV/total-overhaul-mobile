"""Error message catalog (docs/release-beta.md section 6).

Every ``BuildError``/``DeployError``/``ConfigError``/``ManifestError``/
``DeviceError``/``ClearanceError``/``PlanRefused``/``TransferRefused`` code
raised anywhere in ``src/`` gets an entry here: a one-line title, what
happened, what was not changed, and the next action.  ``AdbError`` and its
message-only subclasses, and the other message-only classes
(``ConfigError``, ``TransportError``, ``StagingRefused``,
``AssemblyRefused``), have no ``.code`` attribute, so they are keyed by class
name instead, exactly as section 6 describes for ``AdbError``.

``ClearanceError`` (W1b) does not exist in this tree yet; its beta codes are
listed in section 6 and are curated below so the catalog is ready the moment
that module merges.
"""

from __future__ import annotations

from dataclasses import dataclass

UNKNOWN_CODE = "__unknown__"


@dataclass(frozen=True)
class CatalogEntry:
    code: str
    title: str
    happened: str
    unchanged: str
    next_action: str


def _entry(code: str, title: str, happened: str, unchanged: str, next_action: str) -> CatalogEntry:
    return CatalogEntry(code, title, happened, unchanged, next_action)


# Phrasing shared by most "nothing was written" failures.
_NOTHING_WRITTEN = "Nothing on disk or on the phone was changed."
_NOTHING_WRITTEN_SOURCE = "The source tree and the phone were not touched."

_CURATED: dict[str, CatalogEntry] = {
    # Beta-added codes, section 6's catalog checklist for W2 (N3).
    "cancelled": _entry(
        "cancelled", "Build cancelled",
        "The build stopped at your request.",
        "The stage in progress has no complete record; a changed input or the same TOML will resume it.",
        "Resume with the same workspace, or review inputs first.",
    ),
    "code_digest_unavailable": _entry(
        "code_digest_unavailable", "Code digest unavailable",
        "The build could not hash its own package sources, so it refused to run rather than produce a build with no provenance.",
        _NOTHING_WRITTEN,
        "Reinstall or rebuild the portable package; report this if it recurs on an official build.",
    ),
    "audit_source_missing": _entry(
        "audit_source_missing", "Audit source missing",
        "tom audit could not find the source configuration to scan.",
        _NOTHING_WRITTEN_SOURCE,
        "Fix the source.config path, then re-run audit.",
    ),
    "audit_source_invalid": _entry(
        "audit_source_invalid", "Audit source invalid",
        "tom audit could not parse the source configuration.",
        _NOTHING_WRITTEN_SOURCE,
        "Fix the profile, then re-run audit.",
    ),
    "audit_engine_unknown": _entry(
        "audit_engine_unknown", "Unknown engine profile",
        "The configured build.engine key has no matching engine profile.",
        _NOTHING_WRITTEN_SOURCE,
        "Choose a supported engine key, then re-run audit.",
    ),
    "audit_items_empty": _entry(
        "audit_items_empty", "No content or groundcover to audit",
        "The resolved config has no content or groundcover names to check.",
        _NOTHING_WRITTEN_SOURCE,
        "Fix the profile, then re-run audit.",
    ),
    "audit_scan_failed": _entry(
        "audit_scan_failed", "Audit scan failed",
        "tom audit could not finish scanning the data directories.",
        _NOTHING_WRITTEN_SOURCE,
        "Fix the profile, then re-run audit.",
    ),
    "audit_cancelled": _entry(
        "audit_cancelled", "Audit cancelled",
        "The audit stopped at your request before it finished.",
        "No clearance file was written.",
        "Re-run audit when ready.",
    ),
    "audit_output_inside_repository": _entry(
        "audit_output_inside_repository", "Audit output inside a Git repository",
        "The clearance output path is inside a Git repository.",
        _NOTHING_WRITTEN_SOURCE,
        "Choose an output path outside any repository, then re-run audit.",
    ),
    "audit_output_unwritable": _entry(
        "audit_output_unwritable", "Audit output not writable",
        "tom audit could not write the clearance file to the chosen path.",
        _NOTHING_WRITTEN_SOURCE,
        "Choose a writable output path, then re-run audit.",
    ),
    # A representative, hand-curated core of the alpha-era codes most
    # visible to the GUI; the rest are filled in programmatically below so
    # every raised code in src/ still resolves to a real entry.
    "source_config_missing": _entry(
        "source_config_missing", "Source configuration missing",
        "openmw.cfg could not be found at the configured path.",
        _NOTHING_WRITTEN_SOURCE,
        "Pick the correct openmw.cfg file or its folder.",
    ),
    "compatibility_clearance_missing": _entry(
        "compatibility_clearance_missing", "Compatibility clearance missing",
        "No compatibility clearance file is configured or the configured one does not exist.",
        _NOTHING_WRITTEN,
        "Run audit on step 2, or point to an existing clearance file.",
    ),
    "compatibility_clearance_invalid": _entry(
        "compatibility_clearance_invalid", "Compatibility clearance invalid",
        "The compatibility clearance file could not be read.",
        _NOTHING_WRITTEN,
        "Re-run audit, or fix the clearance file.",
    ),
    "compatibility_not_verified": _entry(
        "compatibility_not_verified", "Compatibility not verified",
        "A required plugin's capability was not verified by the clearance.",
        _NOTHING_WRITTEN,
        "Fix the profile, then re-run audit.",
    ),
    "compatibility_missing": _entry(
        "compatibility_missing", "Compatibility clearance missing",
        "A compatibility clearance is required and none was configured.",
        _NOTHING_WRITTEN,
        "Fix the profile, then re-run audit.",
    ),
    "output_inside_repository": _entry(
        "output_inside_repository", "Output folder inside a Git repository",
        "The output staging folder is inside a Git repository.",
        _NOTHING_WRITTEN,
        "Choose a staging folder outside any repository.",
    ),
    "output_unwritable": _entry(
        "output_unwritable", "Output folder not writable",
        "The build could not write to the output staging folder.",
        _NOTHING_WRITTEN,
        "Choose a writable staging folder.",
    ),
    "atlas_encoder_missing": _entry(
        "atlas_encoder_missing", "texconv not found",
        "The pinned atlas policy needs texconv and none was found at the configured path.",
        _NOTHING_WRITTEN,
        "Point to a texconv executable, or switch to keep-original.",
    ),
    "atlas_encoder_mismatch": _entry(
        "atlas_encoder_mismatch", "texconv does not match the pinned build",
        "The configured texconv's SHA-256 does not match the pinned reference encoder.",
        _NOTHING_WRITTEN,
        "Install the pinned texconv build, or switch to keep-original.",
    ),
    "insufficient_free_space": _entry(
        "insufficient_free_space", "Not enough free space",
        "The staging folder does not have enough free space for the configured budget and reserve.",
        _NOTHING_WRITTEN,
        "Free up space, lower the budget, or choose a different staging folder.",
    ),
    "device_missing": _entry(
        "device_missing", "No device selected",
        "No adb device matches the explicit serial, or none was chosen.",
        _NOTHING_WRITTEN,
        "Connect the device, then Refresh and select it explicitly.",
    ),
    "device_unauthorized": _entry(
        "device_unauthorized", "Device unauthorized",
        "The device has not approved the USB/wireless debugging prompt yet.",
        _NOTHING_WRITTEN,
        "Approve the debugging prompt on the device, then Refresh.",
    ),
    "device_offline": _entry(
        "device_offline", "Device offline",
        "adb reports the device as offline.",
        _NOTHING_WRITTEN,
        "Reconnect the device, then Refresh.",
    ),
    "device_ambiguous": _entry(
        "device_ambiguous", "Device serial is ambiguous",
        "More than one row matches the same adb serial (e.g. USB and wireless both connected).",
        _NOTHING_WRITTEN,
        "Disconnect one route, then Refresh and select the remaining row.",
    ),
    "device_route_unknown": _entry(
        "device_route_unknown", "Device route is neither USB nor wireless",
        "adb could not classify this row's transport.",
        _NOTHING_WRITTEN,
        "Reconnect using a supported transport, then Refresh.",
    ),
    "identity_serialno_unreadable": _entry(
        "identity_serialno_unreadable", "Device serial number unreadable",
        "The device's ro.serialno property is empty, so its identity cannot be keyed safely.",
        _NOTHING_WRITTEN,
        "Try a different USB cable/port or device.",
    ),
    "replace_not_confirmed": _entry(
        "replace_not_confirmed", "Replacement not confirmed",
        "A recognized existing installation was found and the replacement prompt was not confirmed.",
        _NOTHING_WRITTEN,
        "Review the existing installation, then confirm or cancel explicitly.",
    ),
    "recognized_installation": _entry(
        "recognized_installation", "Existing installation recognized",
        "The target already holds a recognized Total Overhaul Mobile installation.",
        _NOTHING_WRITTEN,
        "Confirm replacement to continue, or cancel to leave it untouched.",
    ),
    "transport_mismatch": _entry(
        "transport_mismatch", "Transport does not match the configured route",
        "The selected device's route does not match the transport configured for this session.",
        _NOTHING_WRITTEN,
        "Select a device on the configured transport, or change the transport.",
    ),
}

# Message-only exception classes (no .code attribute): keyed by class name,
# exactly as section 6 keys AdbError's subclasses.
_CLASS_FALLBACK: dict[str, CatalogEntry] = {
    "AdbError": _entry(
        "adb_error", "adb command failed",
        "An adb command did not complete successfully.",
        _NOTHING_WRITTEN,
        "Check the adb path and device connection, then retry.",
    ),
    "ArgvTooLong": _entry(
        "adb_argv_too_long", "adb command line too long",
        "The adb command exceeded the platform's argument length limit.",
        _NOTHING_WRITTEN,
        "This is an internal batching limit; report it if it recurs.",
    ),
    "AdbTimeout": _entry(
        "adb_timeout", "adb command timed out",
        "An adb command did not finish within its time budget.",
        _NOTHING_WRITTEN,
        "Check the device connection and retry.",
    ),
    "AdbOutputTooLarge": _entry(
        "adb_error", "adb produced too much output",
        "An adb command's output exceeded the configured cap.",
        _NOTHING_WRITTEN,
        "Report this if it recurs; it should not happen in normal use.",
    ),
    "ConfigError": _entry(
        "config_error", "Configuration invalid",
        "The configuration file or an override value failed validation.",
        _NOTHING_WRITTEN,
        "Fix the reported key on the review step and retry.",
    ),
    "TransportError": _entry(
        "transport_error", "Device transport failed",
        "A device transport command (stat, ls, push or pull) failed or returned an unexpected result.",
        _NOTHING_WRITTEN,
        "Check the device connection, then retry.",
    ),
    "StagingRefused": _entry(
        "staging_refused", "Local staging refused",
        "A local copy did not verify (size or hash mismatch) and was not used.",
        _NOTHING_WRITTEN,
        "Retry; if it recurs, check local disk health.",
    ),
    "AssemblyRefused": _entry(
        "assembly_refused", "Assembly refused",
        "The local assembly stage refused to continue because a safety check failed.",
        _NOTHING_WRITTEN,
        "Review the Details and retry the build.",
    ),
}

# Every other code literal raised in src/ (grep: raise <Class>("<code>", ...),
# including the _require_file(..., "<code>", ...) helper in pipeline/build.py)
# as of this commit.  Entries are generated so every one of these resolves
# to a real catalog entry rather than the unknown-code fallback; the curated
# dict above overrides any of these by code string.
_DISCOVERED_CODES: tuple[str, ...] = (
    # AtlasDependencyError / AtlasValidationError
    "atlas_candidate_ambiguous", "atlas_candidate_protected", "atlas_encoder_failed",
    "atlas_encoder_mismatch", "atlas_encoder_missing", "atlas_encoder_timeout",
    "atlas_output_missing", "atlas_policy_invalid", "atlas_source_missing",
    "atlas_unsupported_format", "atlas_unsupported_semantics",
    "atlas_header_mismatch", "atlas_validation_failed",
    # BuildError
    "assembly_blocked", "assembly_failed", "assembly_payload_mismatch", "atlas_failed",
    "atlas_override_missing", "bundle_failed", "compatibility_clearance_invalid",
    "compatibility_clearance_missing", "extra_file_invalid", "extra_file_missing",
    "inventory_blocked", "inventory_failed", "inventory_profile_invalid",
    "mobile_config_failed", "mobile_config_invalid", "output_inside_repository",
    "output_unwritable", "source_changed_since_inventory", "source_config_invalid",
    "texture_plan_empty", "texture_plan_failed", "texture_staging_failed",
    "unknown_stage", "source_config_missing", "source_base_config_missing",
    "source_settings_missing", "mobile_config_missing",
    # DeployError
    "adb_missing", "bundle_invalid", "bundle_missing", "config_plan_invalid",
    "config_root_launcher_owned", "config_target_overlap", "device_serial_missing",
    "game_root_invalid", "payload_missing", "target_root_missing",
    "transport_invalid", "verification_level",
    # DeviceError
    "adb_unavailable", "device_ambiguous", "device_listing_malformed",
    "device_listing_too_large", "device_missing", "device_offline",
    "device_route_unknown", "device_state", "device_unauthorized",
    "identity_serialno_unreadable", "identity_unreadable", "wsa_endpoint_required",
    "wsa_identity_fingerprint_mismatch", "wsa_identity_host_mismatch",
    "wsa_identity_id_unreadable", "wsa_identity_kernel_mismatch",
    # ManifestError
    "assembly_manifest_invalid", "final_manifest_duplicate",
    "final_manifest_hash_missing", "payload_empty", "payload_symlink",
    # PlanRefused
    "config_file_missing", "config_path_outside_root", "config_path_unsafe",
    "config_root_unsafe", "duplicate_target_path", "invalid_hash", "invalid_size",
    "manifest_bad_json", "manifest_bad_row", "manifest_blank_line", "manifest_empty",
    "manifest_line_too_long", "manifest_missing", "manifest_missing_field",
    "payload_escape", "payload_file_missing", "payload_hash_mismatch",
    "payload_hash_missing", "payload_size_mismatch", "reserved_target_path",
    "unsafe_target_path",
    # TransferRefused
    "config_hash_mismatch", "config_hash_unreadable", "config_identity_mismatch",
    "config_incomplete", "config_marker_invalid", "config_marker_verify_failed",
    "config_mismatch", "config_modified", "config_not_directory", "config_not_owned",
    "config_recognized", "config_root_missing", "critical_hash_mismatch",
    "critical_hash_unavailable", "critical_pull_failed", "device_toolbox_incomplete",
    "free_space_unreadable", "full_hash_unavailable", "game_root_missing",
    "identity_mismatch", "insufficient_device_space", "journal_missing",
    "marker_verify_failed", "outside_target", "recognized_installation",
    "remote_dir_missing", "remote_file_missing", "remote_hash_missing",
    "remote_listing_record", "remote_listing_too_large", "remote_path_too_long",
    "remote_path_unsafe", "remote_stat_missing", "replace_not_confirmed",
    "replacement_incomplete", "route_mismatch", "saves_inside_target",
    "target_changed", "target_marker_invalid", "target_not_directory",
    "target_not_owned", "target_not_scoped", "target_outside_game_root",
    "transport_mismatch", "verification_extra", "verification_hash",
    "verification_missing", "verification_size", "verify_size",
    # ClearanceError (W1b, not merged yet; curated above too)
    "audit_source_missing", "audit_source_invalid", "audit_engine_unknown",
    "audit_items_empty", "audit_scan_failed", "audit_cancelled",
    "audit_output_inside_repository", "audit_output_unwritable",
    "cancelled", "code_digest_unavailable",
)


def _humanize(code: str) -> str:
    return code.replace("_", " ").strip().capitalize()


def _build_catalog() -> dict[str, CatalogEntry]:
    catalog: dict[str, CatalogEntry] = {}
    for code in _DISCOVERED_CODES:
        catalog[code] = _entry(
            code,
            _humanize(code),
            f"The operation reported {code!r}.",
            _NOTHING_WRITTEN,
            "See Details for the raw message, or consult docs/release-beta.md section 6.",
        )
    catalog.update(_CURATED)
    return catalog


CATALOG: dict[str, CatalogEntry] = _build_catalog()

_UNKNOWN_ENTRY = _entry(
    UNKNOWN_CODE, "Unexpected error",
    "An error occurred that this catalog does not recognize.",
    _NOTHING_WRITTEN,
    "See Details for the raw message and the workspace log.",
)


def lookup(code_or_exception: str | BaseException) -> CatalogEntry:
    """Never raises. Falls back to an 'unknown code' entry."""

    if isinstance(code_or_exception, BaseException):
        exc = code_or_exception
        code = getattr(exc, "code", None)
        if isinstance(code, str) and code in CATALOG:
            return CATALOG[code]
        for cls in type(exc).__mro__:
            entry = _CLASS_FALLBACK.get(cls.__name__)
            if entry is not None:
                return entry
        if isinstance(code, str):
            return CATALOG.get(code, _UNKNOWN_ENTRY)
        return _UNKNOWN_ENTRY

    code = code_or_exception
    return CATALOG.get(code, _UNKNOWN_ENTRY)


def format_details(exc: BaseException) -> str:
    code = getattr(exc, "code", type(exc).__name__)
    detail = getattr(exc, "detail", None) or str(exc)
    samples = getattr(exc, "samples", None)
    lines = [f"code: {code}", f"detail: {detail}"]
    if samples:
        lines.append("samples:")
        lines.extend(f"  {item}" for item in list(samples)[:20])
    return "\n".join(lines)
