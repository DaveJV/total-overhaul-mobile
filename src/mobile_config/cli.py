"""Command line for the mobile-config workstream.

Examples (run from the repository root with ``PYTHONPATH=src``)::

    python -m mobile_config generate --summary summary.json \
        --target-root /storage/emulated/0/Android/data/com.ast.openmw/files/OpenMW/data \
        --out C:\\path\\outside\\repo --preset balanced --free-space-gib 77

    python -m mobile_config validate --dir C:\\path\\outside\\repo
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .generate import (
    GenerateOptions,
    PlanError,
    _find_git_root,
    _write_atomic,
    build_plan,
    write_outputs,
)
from .override import build_explicit_override
from .profile import ProfileError, SourceProfile
from .settings import SettingsError, parse_settings_text
from .validate import (
    parse_openmw_text,
    validate_override,
    validate_override_against_plan,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mobile_config",
        description="Generate and validate the OpenMW 0.51 Android config profile.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    generate = sub.add_parser("generate", help="build a validated target config bundle")
    source = generate.add_mutually_exclusive_group(required=True)
    source.add_argument("--summary", type=Path, help="inventory summary.json")
    source.add_argument(
        "--config-dir", type=Path, help="synthetic openmw.cfg directory for tests"
    )
    generate.add_argument("--target-root", required=True, help="absolute POSIX target root")
    generate.add_argument("--out", type=Path, required=True, help="staging directory outside Git")
    generate.add_argument("--preset", default="balanced", choices=["battery", "balanced", "quality"])
    generate.add_argument("--source-settings", type=Path, help="PC settings.cfg for diffing only")
    generate.add_argument("--manifest", type=Path, help="inventory manifest.jsonl guard")
    generate.add_argument("--free-space-gib", type=float, help="freshly measured phone free space")
    generate.add_argument("--reserve-gib", type=float, default=10.0)
    generate.add_argument("--planning-min-gib", type=float, default=40.0)
    generate.add_argument("--planning-max-gib", type=float, default=50.0)
    generate.add_argument("--resolution", default="native", help="native or WIDTHxHEIGHT")
    generate.add_argument(
        "--texture-tier",
        default="1024",
        choices=["1024"],
        help="approved texture tier (1024 only)",
    )
    generate.add_argument(
        "--libgl-shrink",
        default="",
        choices=["", "off", "low", "medium", "high"],
        help="override the preset LIBGL_SHRINK recommendation",
    )
    generate.add_argument(
        "--app-files-dir",
        default="",
        help="app-private files dir for launcher-injected data (default derived from package)",
    )
    generate.add_argument(
        "--user-config-dir",
        default="",
        help="external user config dir passed to OpenMW with --config",
    )
    generate.add_argument(
        "--user-files-dir",
        default="",
        help="public OpenMW user-data root (default derived from package)",
    )
    generate.add_argument("--device-serial", default="EXPLICIT_ADB_SERIAL")
    generate.add_argument("--package", default="com.ast.openmw")
    generate.add_argument(
        "--no-defaults-overrides",
        action="store_true",
        help="do not override launcher defaults.bin values from settings.cfg",
    )
    generate.add_argument("--dry-run", action="store_true", help="validate without writing")
    generate.add_argument("--json", action="store_true", help="print the plan summary as JSON")

    explicit = sub.add_parser(
        "explicit-override",
        help="build a replace= override for an explicit on-device test root",
    )
    explicit.add_argument("--target-root", required=True, help="absolute POSIX game root")
    explicit.add_argument(
        "--layer",
        action="append",
        default=[],
        required=True,
        help="target-relative data directory, in load order (repeatable)",
    )
    explicit.add_argument(
        "--content",
        action="append",
        default=[],
        required=True,
        help="content entry, in load order (repeatable)",
    )
    explicit.add_argument("--fallback-archive", action="append", default=[])
    explicit.add_argument("--groundcover", action="append", default=[])
    explicit.add_argument("--encoding", default="win1252")
    explicit.add_argument("--package", default="com.ast.openmw")
    explicit.add_argument("--app-files-dir", default="")
    explicit.add_argument("--user-files-dir", default="")
    explicit.add_argument("--user-config-dir", default="")
    explicit.add_argument("--out", type=Path, required=True)
    explicit.add_argument("--json", action="store_true")

    validate = sub.add_parser("validate", help="verify a generated bundle on disk")
    validate.add_argument("--dir", type=Path, required=True)
    validate.add_argument("--json", action="store_true")

    validate_override = sub.add_parser(
        "validate-override",
        help="verify an override file against a config-plan mapping",
    )
    validate_override.add_argument("--plan", type=Path, required=True)
    validate_override.add_argument("--override", type=Path)
    validate_override.add_argument("--json", action="store_true")
    return parser


def _load_profile(args: argparse.Namespace) -> SourceProfile:
    if args.summary:
        summary = json.loads(args.summary.read_text(encoding="utf-8"))
        return SourceProfile.from_summary(summary)
    return SourceProfile.from_config(args.config_dir)


def _cmd_generate(args: argparse.Namespace) -> int:
    try:
        profile = _load_profile(args)
        options = GenerateOptions(
            target_root=args.target_root,
            preset=args.preset,
            include_defaults_overrides=not args.no_defaults_overrides,
            planning_min_gib=args.planning_min_gib,
            planning_max_gib=args.planning_max_gib,
            reserve_gib=args.reserve_gib,
            free_space_gib=args.free_space_gib,
            resolution=args.resolution,
            device_serial=args.device_serial,
            package=args.package,
            texture_tier=args.texture_tier,
            libgl_shrink=args.libgl_shrink,
            app_files_dir=args.app_files_dir,
            user_config_dir=args.user_config_dir,
            user_files_dir=args.user_files_dir,
        )
        bundle = build_plan(
            profile,
            options,
            source_settings_path=args.source_settings,
            manifest_path=args.manifest,
        )
        written = write_outputs(bundle, args.out, dry_run=args.dry_run)
    except (PlanError, ProfileError, SettingsError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    summary = {
        "dry_run": written["dry_run"],
        "out_dir": written["out_dir"],
        "preset": bundle.plan["settings"]["preset"],
        "blockers": len(bundle.plan["blockers"]),
        "validation_errors": bundle.validation.errors,
        "validation_warnings": bundle.validation.warnings,
        "budget": bundle.plan["budget"],
        "files": written["files"],
    }
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(
            f"{'dry run' if written['dry_run'] else 'wrote'} "
            f"{len(written['files'])} file(s) for preset "
            f"{bundle.plan['settings']['preset']} in {written['out_dir']}"
        )
        print(f"blockers: {len(bundle.plan['blockers'])}")
        print(f"validation errors: {len(bundle.validation.errors)}")
        for error in bundle.validation.errors:
            print(f"  - {error}")
        print(f"budget: {bundle.plan['budget']['planning_status']} / "
              f"{bundle.plan['budget']['hard_cap_status']}")
    return 1 if bundle.validation.errors else 0


def _cmd_explicit_override(args: argparse.Namespace) -> int:
    try:
        plan = build_explicit_override(
            args.target_root,
            args.layer,
            content=args.content,
            fallback_archives=args.fallback_archive,
            groundcover=args.groundcover,
            encoding=args.encoding,
            package=args.package,
            app_files_dir=args.app_files_dir,
            user_config_dir=args.user_config_dir,
            user_files_dir=args.user_files_dir,
        )
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    report = validate_override(
        text=plan.text,
        expected_data_dirs=plan.data_dirs,
        expected_fallback=plan.fallback_archives,
        expected_content=plan.content,
        expected_groundcover=plan.groundcover,
        expected_encoding=args.encoding,
        expected_replace=plan.replace,
        launcher_data_dirs=plan.preserved_launcher_data,
        launcher_content=plan.preserved_launcher_content,
        engine_data_dirs=plan.engine_data,
    )
    errors = list(plan.errors) + list(report.errors)
    warnings = list(plan.warnings) + list(report.warnings)

    out_dir = args.out
    repository = _find_git_root(out_dir)
    if repository is not None:
        print(
            f"error: refusing to write generated config inside a Git repository: "
            f"{out_dir} (repository root {repository})",
            file=sys.stderr,
        )
        return 2
    out_dir.mkdir(parents=True, exist_ok=True)
    override_path = out_dir / "openmw.cfg"
    _write_atomic(override_path, plan.text)
    install_path = f"{plan.config_dir}/openmw.cfg"
    document = {
        "schema": "mobile-config-explicit-override-v1",
        "target_root": args.target_root,
        "layers": list(args.layer),
        "commandline_preference": "commandLine",
        "commandline_value": plan.commandline,
        "config_dir": plan.config_dir,
        "install_path": install_path,
        "replace": list(plan.replace),
        "replace_config": False,
        "data_dirs": list(plan.data_dirs),
        "content": list(plan.content),
        "groundcover": list(plan.groundcover),
        "fallback_archives": list(plan.fallback_archives),
        "engine_data_dirs": list(plan.engine_data),
        "preserved_launcher_data": list(plan.preserved_launcher_data),
        "preserved_launcher_content": list(plan.preserved_launcher_content),
        "runtime_verified": False,
        "device_write_required": True,
        "validation": report.to_dict(),
        "warnings": warnings,
        "errors": errors,
    }
    _write_atomic(
        out_dir / "override-plan.json",
        json.dumps(document, indent=2, ensure_ascii=False) + "\n",
    )
    instructions = (
        "# On-device test override\n\n"
        f"Target root: `{args.target_root}`\n\n"
        "## Install (manual, on the phone)\n\n"
        f"1. Create `{plan.config_dir}` if it does not exist.\n"
        f"2. Copy this folder's `openmw.cfg` to `{install_path}`.\n"
        "3. Do not replace the launcher's own user config; this is a separate\n"
        "   higher-priority config directory.\n\n"
        "## Launcher setting\n\n"
        "Open the launcher settings and set **Command line** to:\n\n"
        f"```\n{plan.commandline}\n```\n\n"
        "The launcher only forwards the preference when it contains `--`.\n\n"
        "## Verify in `openmw.log`\n\n"
        "- `Loading config file: ...` shows the override directory.\n"
        "- `Adding data directory` shows the vfs-mw, base and mod layers in order.\n"
        "- `Loading content file` ends with the declared content and the launcher scripts.\n\n"
        "This file is an override candidate. It has not been applied to a device\n"
        "and no runtime result is claimed.\n"
    )
    _write_atomic(out_dir / "README.md", instructions)

    summary = {
        "out_dir": str(out_dir),
        "override": str(override_path),
        "install_path": install_path,
        "commandline": plan.commandline,
        "layers": len(args.layer),
        "data_dirs": len(plan.data_dirs),
        "content": len(plan.content),
        "errors": errors,
        "warnings": warnings,
    }
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(f"wrote override candidate: {override_path}")
        print(f"install as: {install_path}")
        print(f"launcher commandLine: {plan.commandline}")
        print(f"layers: {len(args.layer)}  data dirs: {len(plan.data_dirs)}  content: {len(plan.content)}")
        for error in errors:
            print(f"  error: {error}")
    return 1 if errors else 0


def _cmd_validate_override(args: argparse.Namespace) -> int:
    plan_path = args.plan
    override_path = args.override or (plan_path.parent / "openmw-user-override.cfg")
    if not plan_path.is_file():
        print(f"error: missing plan: {plan_path}", file=sys.stderr)
        return 2
    if not override_path.is_file():
        print(f"error: missing override: {override_path}", file=sys.stderr)
        return 2
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        text = override_path.read_text(encoding="utf-8")
        report = validate_override_against_plan(plan, text)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    result = {
        "plan": str(plan_path),
        "override": str(override_path),
        "status": "pass" if not report.errors else "fail",
        "errors": report.errors,
        "warnings": report.warnings,
        "checks": [check.to_dict() for check in report.checks],
    }
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"{result['status']}: {override_path}")
        for error in report.errors:
            print(f"  - {error}")
        for warning in report.warnings:
            print(f"  warning: {warning}")
    return 0 if not report.errors else 1


def _cmd_validate(args: argparse.Namespace) -> int:
    directory = args.dir
    artifacts_path = directory / "artifacts.json"
    errors: list[str] = []
    warnings: list[str] = []
    if not artifacts_path.is_file():
        print(f"error: no artifacts.json in {directory}", file=sys.stderr)
        return 2
    artifacts = json.loads(artifacts_path.read_text(encoding="utf-8"))
    for name, item in artifacts.get("files", {}).items():
        path = directory / name
        if not path.is_file():
            errors.append(f"missing artifact: {name}")
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != item.get("sha256"):
            errors.append(f"hash mismatch: {name}")

    openmw_path = directory / "openmw.cfg"
    if openmw_path.is_file():
        parsed = parse_openmw_text(openmw_path.read_text(encoding="utf-8"))
        if parsed["error"]:
            errors.append(f"openmw.cfg: {parsed['error']}")
        if parsed["unknown"]:
            errors.append(f"openmw.cfg unexpected keys: {parsed['unknown'][:5]}")
        if not parsed["content"]:
            errors.append("openmw.cfg has no content entries")
        if len(set(parsed["content"])) != len(parsed["content"]):
            errors.append("openmw.cfg repeats a content entry")
    else:
        errors.append("missing openmw.cfg")

    settings_path = directory / "settings.cfg"
    if settings_path.is_file():
        try:
            parsed_settings, duplicates = parse_settings_text(
                settings_path.read_text(encoding="utf-8")
            )
            if duplicates:
                errors.append(f"settings.cfg duplicate keys: {duplicates}")
            if not parsed_settings:
                warnings.append("settings.cfg has no effective keys")
        except SettingsError as exc:
            errors.append(f"settings.cfg: {exc}")
    else:
        errors.append("missing settings.cfg")

    result = {
        "dir": str(directory),
        "errors": errors,
        "warnings": warnings,
        "status": "pass" if not errors else "fail",
    }
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"{'pass' if not errors else 'FAIL'}: {directory}")
        for error in errors:
            print(f"  - {error}")
        for warning in warnings:
            print(f"  warning: {warning}")
    return 0 if not errors else 1


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        return _cmd_generate(args)
    if args.command == "explicit-override":
        return _cmd_explicit_override(args)
    if args.command == "validate":
        return _cmd_validate(args)
    if args.command == "validate-override":
        return _cmd_validate_override(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
