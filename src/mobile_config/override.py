"""Source-verified user-config override candidate for the Android launcher.

OpenMW 0.51 merges configuration layers in ``configurationmanager.cpp``.  A
directory passed with ``--config`` is loaded after the launcher's global
``openmw.cfg`` and is therefore higher priority.  A ``replace=data`` (and
``replace=content``, ``replace=groundcover``, ``replace=fallback-archive``)
line in that later layer replaces the lower layer's composing value instead of
appending to it.

That gives exactly one safe override shape: the later layer repeats the full
intended lists and replaces the launcher lists.  It must also repeat the
launcher-injected runtime layer (the handheld, launcher-settings and cheats
data directories/content files) or those scripts would be silently dropped.
``replace=config`` is never emitted: it would discard every config below the
local/global base.

The candidate is a file plus a launcher ``commandLine`` recommendation.  The
launcher's ``CommandlineParser`` only forwards the preference when the string
contains ``--``; ``--resources`` is always prepended, so ``--config`` works.
Nothing here proves the runtime result.  Applying the file and the preference
is a device write and needs explicit approval plus the protocol checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .paths import TargetLayout, TargetPathError, validate_target_root

REPLACE_KEYS = ("data", "content", "groundcover", "fallback-archive")

# The launcher writes these directories and content files on every start, even
# when the optional mode is off (the content file is then empty).  They are part
# of the effective runtime layer and must not disappear when replace= is used.
LAUNCHER_DATA_COMPONENTS = ("handheld", "launcher-settings", "cheats")
LAUNCHER_CONTENT_FILES = (
    "handheld.omwscripts",
    "launcher-settings.omwscripts",
    "cheats.omwscripts",
)
LAUNCHER_SETTINGS_CONTENT = "launcher-settings.omwscripts"
OPTIONAL_FONT_DATA_COMPONENT = "fontsize"

def default_user_config_dir(package: str) -> str:
    return f"/storage/emulated/0/Android/data/{package}/files/OpenMW/config"

SOURCE_EVIDENCE = (
    "OpenMW 0.51 components/files/configurationmanager.cpp "
    "(tag openmw-0.51.0): loadConfig(local) -> loadConfig(global) -> "
    "addExtraConfigDirs(--config / config=) -> reverse merge",
    "replace=<name> makes the current source replace lower-priority composing "
    "values; replace=config discards all but the local/global base",
    "Andiweli MainActivity.generateOpenmwCfg writes data/content/groundcover/"
    "fallback-archive from the launcher database",
    "Andiweli LuaSettingsController always appends "
    "content=launcher-settings.omwscripts and data=<files>/launcher-settings",
    "Andiweli HandheldController and CheatsController always append their "
    "data directory and (possibly empty) content file",
    "Andiweli GameActivity.getArguments builds --resources <path> <commandLine>; "
    "CommandlineParser only forwards the preference when it contains '--'",
)


@dataclass
class OverridePlan:
    text: str
    data_dirs: list[str]
    content: list[str]
    groundcover: list[str]
    fallback_archives: list[str]
    replace: list[str]
    commandline: str
    config_dir: str
    preserved_launcher_data: list[str] = field(default_factory=list)
    preserved_launcher_content: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        return {
            "schema": "mobile-config-override-v1",
            "mechanism": "OpenMW --config directory loaded after the launcher global openmw.cfg",
            "commandline_preference": "commandLine",
            "commandline_value": self.commandline,
            "config_dir": self.config_dir,
            "target_filename": "openmw.cfg",
            "install_note": (
                "Copy this candidate to <config_dir>/openmw.cfg on the device; "
                "OpenMW always loads a directory's openmw.cfg."
            ),
            "replace": list(self.replace),
            "replace_config": False,
            "data_dirs": list(self.data_dirs),
            "content": list(self.content),
            "groundcover": list(self.groundcover),
            "fallback_archives": list(self.fallback_archives),
            "preserved_launcher_data": list(self.preserved_launcher_data),
            "preserved_launcher_content": list(self.preserved_launcher_content),
            "runtime_verified": False,
            "device_write_required": True,
            "source_evidence": list(SOURCE_EVIDENCE),
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


def default_app_files_dir(package: str) -> str:
    return f"/data/user/0/{package}/files"


def _require_posix_directory(value: str, label: str) -> None:
    try:
        validate_target_root(value)
    except TargetPathError as exc:
        raise TargetPathError(f"{label}: {exc}") from exc


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def build_override(
    profile,
    layout: TargetLayout,
    *,
    package: str,
    app_files_dir: str = "",
    user_config_dir: str = "",
) -> OverridePlan:
    """Build the user ``openmw.cfg`` candidate and its command-line fallback."""
    app_files = app_files_dir or default_app_files_dir(package)
    config_dir = user_config_dir or default_user_config_dir(package)
    _require_posix_directory(app_files, "app files dir")
    _require_posix_directory(config_dir, "user config dir")

    launcher_data = [f"{app_files}/{name}" for name in LAUNCHER_DATA_COMPONENTS]
    data_dirs = _unique(list(layout.target_dirs()) + launcher_data)

    content = list(profile.content)
    preserved_content: list[str] = []
    for name in LAUNCHER_CONTENT_FILES:
        if name in content:
            # Keep the author's position if the source already declared it.
            preserved_content.append(name)
            continue
        content.append(name)
        preserved_content.append(name)

    text = _render(
        data_dirs=data_dirs,
        content=content,
        groundcover=profile.groundcover,
        fallback_archives=profile.fallback_archives,
        encoding=profile.encoding,
    )
    commandline = f'--config "{config_dir}"'

    plan = OverridePlan(
        text=text,
        data_dirs=data_dirs,
        content=content,
        groundcover=list(profile.groundcover),
        fallback_archives=list(profile.fallback_archives),
        replace=list(REPLACE_KEYS),
        commandline=commandline,
        config_dir=config_dir,
        preserved_launcher_data=launcher_data,
        preserved_launcher_content=preserved_content,
    )
    if LAUNCHER_SETTINGS_CONTENT not in content:
        plan.errors.append(
            "launcher-settings.omwscripts is absent from the override content list"
        )
    if not any(path.endswith("/launcher-settings") for path in data_dirs):
        plan.errors.append("launcher-settings data directory is absent")
    plan.warnings.append(
        "The optional fontsize data directory is only written when TrueType "
        "fonts are on and the requested size is above 18; the recommended "
        "launcher settings keep both off. If either is changed, add "
        f"{app_files}/{OPTIONAL_FONT_DATA_COMPONENT} to the override before "
        "enabling replace=data."
    )
    return plan


def _quote(value: str) -> str:
    # OpenMW reads quoted paths with '&' as the escape character.
    return '"' + value.replace("&", "&&").replace('"', '&"') + '"'


def _render(
    *,
    data_dirs: list[str],
    content: list[str],
    groundcover: list[str],
    fallback_archives: list[str],
    encoding: str,
) -> str:
    lines = [
        "# Generated by total-overhaul-mobile mobile_config.",
        "# User config override candidate for OpenMW 0.51 (Andiweli 0.51.0-20).",
        "# Install as <user config dir>/openmw.cfg and load that directory with",
        "# --config <user config dir> (launcher commandLine preference).",
        "# replace=config is intentionally absent: it would discard the launcher base.",
        "",
    ]
    for name in REPLACE_KEYS:
        lines.append(f"replace={name}")
    for name in fallback_archives:
        lines.append(f"fallback-archive={name}")
    for path in data_dirs:
        lines.append(f"data={_quote(path)}")
    for name in content:
        lines.append(f"content={name}")
    for name in groundcover:
        lines.append(f"groundcover={name}")
    if encoding:
        lines.append(f"encoding={encoding}")
    return "\n".join(lines).rstrip() + "\n"
