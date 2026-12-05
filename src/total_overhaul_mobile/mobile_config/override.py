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

from ..paths import posix_is_within, posix_paths_overlap
from .paths import (
    TargetLayout,
    TargetPathError,
    join_target,
    validate_relative_path,
    validate_target_root,
)

REPLACE_KEYS = ("data", "content", "groundcover", "fallback-archive")

# OpenMW 0.51 `Engine::setDataDirs` inserts `<resources>/vfs` itself, but the
# launcher adds `<user storage>/resources/vfs-mw` as an explicit `data=` line
# (MainActivity.ensureOpenMw051InternalDataPath).  A `replace=data` override
# drops that lower-priority line unless it repeats it, which would remove the
# 0.51 engine fallback scripts.
VFS_MW_RELATIVE = "resources/vfs-mw"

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
    """Return the launcher-owned user config directory.

    The converter never writes here.  It is kept as a documented reference for
    the launcher's own ``--config`` directory and for rollback instructions.
    """

    return f"/storage/emulated/0/Android/data/{package}/files/OpenMW/config"


def default_owned_config_dir(target_root: str) -> str:
    """Return the tool-owned config directory beside the scoped game root.

    The deployer claims this directory with its own marker and refuses to write
    into any pre-existing directory without that marker.  It is intentionally a
    sibling of the game root, never a child, so payload verification and config
    installation cannot collide.
    """

    root = target_root.rstrip("/")
    parent, _, name = root.rpartition("/")
    if not parent or not name:
        raise TargetPathError(
            f"target root cannot host a sibling config directory: {target_root!r}"
        )
    return f"{parent}/{name}-config"


def _check_config_placement(target_root: str, config_dir: str, app_files: str, user_files: str) -> None:
    if posix_paths_overlap(target_root, config_dir):
        raise TargetPathError(
            f"config directory {config_dir!r} overlaps the game root {target_root!r}"
        )
    for label, owned in (
        ("launcher app-private files", app_files),
        ("launcher user-files root", user_files),
    ):
        if posix_is_within(config_dir, owned):
            raise TargetPathError(
                f"config directory {config_dir!r} is inside the {label} {owned!r}; "
                "choose a tool-owned directory outside launcher-owned storage"
            )


def default_user_files_dir(package: str) -> str:
    """Return the public user-data root the launcher calls USER_FILE_STORAGE."""
    return f"/storage/emulated/0/Android/data/{package}/files/OpenMW"


def default_vfs_mw_dir(package: str) -> str:
    return f"{default_user_files_dir(package)}/{VFS_MW_RELATIVE}"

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
    engine_data: list[str] = field(default_factory=list)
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
                "OpenMW always loads a directory's openmw.cfg. <config_dir> is a "
                "tool-owned sibling of the game folder, never the launcher's own "
                "user config directory."
            ),
            "replace": list(self.replace),
            "replace_config": False,
            "data_dirs": list(self.data_dirs),
            "content": list(self.content),
            "groundcover": list(self.groundcover),
            "fallback_archives": list(self.fallback_archives),
            "preserved_launcher_data": list(self.preserved_launcher_data),
            "preserved_launcher_content": list(self.preserved_launcher_content),
            "engine_data_dirs": list(self.engine_data),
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


def _launcher_data(app_files: str) -> list[str]:
    return [f"{app_files}/{name}" for name in LAUNCHER_DATA_COMPONENTS]


def _append_launcher_content(content: list[str]) -> list[str]:
    preserved: list[str] = []
    for name in LAUNCHER_CONTENT_FILES:
        if name in content:
            # Keep the author's position if the source already declared it.
            preserved.append(name)
            continue
        content.append(name)
        preserved.append(name)
    return preserved


def build_override(
    profile,
    layout: TargetLayout,
    *,
    package: str,
    app_files_dir: str = "",
    user_config_dir: str = "",
    user_files_dir: str = "",
) -> OverridePlan:
    """Build the user ``openmw.cfg`` candidate and its command-line fallback."""
    app_files = app_files_dir or default_app_files_dir(package)
    user_files = user_files_dir or default_user_files_dir(package)
    config_dir = user_config_dir or default_owned_config_dir(layout.root)
    _require_posix_directory(app_files, "app files dir")
    _require_posix_directory(config_dir, "user config dir")
    _require_posix_directory(user_files, "user files dir")
    _check_config_placement(layout.root, config_dir, app_files, user_files)

    vfs_mw = f"{user_files}/{VFS_MW_RELATIVE}"
    launcher_data = _launcher_data(app_files)
    data_dirs = _unique([vfs_mw] + list(layout.target_dirs()) + launcher_data)

    content = list(profile.content)
    preserved_content = _append_launcher_content(content)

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
        engine_data=[vfs_mw],
    )
    if LAUNCHER_SETTINGS_CONTENT not in content:
        plan.errors.append(
            "launcher-settings.omwscripts is absent from the override content list"
        )
    if not any(path.endswith("/launcher-settings") for path in data_dirs):
        plan.errors.append("launcher-settings data directory is absent")
    plan.warnings.append(
        "OpenMW 0.51 adds the launcher-owned resources/vfs-mw data directory; "
        f"the override repeats {user_files}/{VFS_MW_RELATIVE} before the game "
        "data so replace=data keeps the engine fallback scripts. Verify that "
        "directory exists before applying."
    )
    plan.warnings.append(
        "The optional fontsize data directory is only written when TrueType "
        "fonts are on and the requested size is above 18; the recommended "
        "launcher settings keep both off. If either is changed, add "
        f"{app_files}/{OPTIONAL_FONT_DATA_COMPONENT} to the override before "
        "enabling replace=data."
    )
    return plan


def build_explicit_override(
    target_root: str,
    layers: list[str],
    *,
    content: list[str],
    fallback_archives: list[str] | None = None,
    groundcover: list[str] | None = None,
    encoding: str = "win1252",
    package: str = "com.ast.openmw",
    app_files_dir: str = "",
    user_config_dir: str = "",
    user_files_dir: str = "",
) -> OverridePlan:
    """Build an override for an explicit, already-existing target root.

    This is for the small on-device layer-order test: the caller names every
    target-relative layer (including ``Data Files``) in the exact order it must
    be loaded.  Unlike :func:`build_override` it does not map PC source paths;
    it is still subject to the same replace/preserve rules.
    """
    _require_posix_directory(target_root, "target root")
    app_files = app_files_dir or default_app_files_dir(package)
    user_files = user_files_dir or default_user_files_dir(package)
    config_dir = user_config_dir or default_owned_config_dir(target_root)
    _require_posix_directory(app_files, "app files dir")
    _require_posix_directory(config_dir, "user config dir")
    _require_posix_directory(user_files, "user files dir")
    _check_config_placement(target_root, config_dir, app_files, user_files)

    errors: list[str] = []
    warnings: list[str] = []
    if not layers:
        errors.append("explicit override has no data layers")
    seen: set[str] = set()
    normalized_layers: list[str] = []
    for layer in layers:
        try:
            validate_relative_path(layer)
        except TargetPathError as exc:
            errors.append(str(exc))
            continue
        if layer.startswith("/"):
            errors.append(f"data layer must be relative to the target root: {layer!r}")
            continue
        if layer in seen:
            errors.append(f"data layer appears more than once: {layer!r}")
            continue
        seen.add(layer)
        normalized_layers.append(layer)
    if "Data Files" not in seen:
        errors.append("explicit override must include the base 'Data Files' layer")
    if not content:
        errors.append("explicit override has no content entries")
    if "Morrowind.esm" not in content:
        warnings.append(
            "content does not include Morrowind.esm; verify the master list before use"
        )

    unique_content = _unique(list(content))
    if len(unique_content) != len(list(content)):
        errors.append("content list repeats an entry")
    for name in unique_content:
        if not name or "\n" in name or "\r" in name:
            errors.append(f"invalid content entry: {name!r}")
    preserved_content = _append_launcher_content(unique_content)

    fallback = list(fallback_archives or [])
    ground = list(groundcover or [])
    for name in fallback + ground:
        if not name or "\n" in name or "\r" in name:
            errors.append(f"invalid archive or groundcover entry: {name!r}")

    vfs_mw = f"{user_files}/{VFS_MW_RELATIVE}"
    launcher_data = _launcher_data(app_files)
    data_dirs = _unique(
        [vfs_mw]
        + [join_target(target_root, layer) for layer in normalized_layers]
        + launcher_data
    )

    text = _render(
        data_dirs=data_dirs,
        content=unique_content,
        groundcover=ground,
        fallback_archives=fallback,
        encoding=encoding,
    )
    plan = OverridePlan(
        text=text,
        data_dirs=data_dirs,
        content=unique_content,
        groundcover=ground,
        fallback_archives=fallback,
        replace=list(REPLACE_KEYS),
        commandline=f'--config "{config_dir}"',
        config_dir=config_dir,
        preserved_launcher_data=launcher_data,
        preserved_launcher_content=preserved_content,
        engine_data=[vfs_mw],
        errors=errors,
        warnings=warnings,
    )
    if LAUNCHER_SETTINGS_CONTENT not in plan.content:
        plan.errors.append(
            "launcher-settings.omwscripts is absent from the override content list"
        )
    if not any(path.endswith("/launcher-settings") for path in plan.data_dirs):
        plan.errors.append("launcher-settings data directory is absent")
    plan.warnings.append(
        f"OpenMW 0.51 vfs-mw is repeated first as {vfs_mw}; verify it exists on "
        "the device before applying replace=data."
    )
    plan.warnings.append(
        "The optional fontsize data directory is only written when TrueType "
        "fonts are on and the requested size is above 18. If that changes, add "
        f"{user_files}/{OPTIONAL_FONT_DATA_COMPONENT} before the launcher data "
        "directories."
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
