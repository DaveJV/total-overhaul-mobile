"""Root CLI: one build command, explicit stage commands and a separate deploy.

``tom build`` is the reproducible entry point.  ``tom stage <name>`` runs the
same pipeline through one diagnostic stage.  ``tom deploy`` is the only command
that may contact a transfer backend, and it fails closed when no backend is
available.  No command requires ADB except an explicit deploy.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .compatibility.clearance import ClearanceError, generate_clearance
from .pipeline.build import STAGES, BuildError, run_build
from .pipeline.config import ConfigError, load_config
from .pipeline.deploy import DeployError, deploy_bundle, plan_deploy
from .pipeline.manifest import FinalRow, ManifestError, verify_payload
from .pipeline.stages import StageEngine
from .pipeline.util import find_git_root, read_json

PROGRAM = "tom"


def _add_build_options(parser: argparse.ArgumentParser, *, include_stage: bool) -> None:
    if include_stage:
        parser.add_argument("stage", choices=STAGES, help="run through this stage only")
    parser.add_argument("--config", type=Path, help="TOML configuration file")
    parser.add_argument("--staging", type=Path, help="output staging root (outside Git)")
    parser.add_argument(
        "--target-root", help="absolute POSIX game root used by the generated config"
    )
    parser.add_argument("--encoder", type=Path, help="user-owned pinned texconv binary")
    parser.add_argument(
        "--atlas-policy",
        choices=("pinned-required", "keep-original"),
        help="require the pinned encoder or keep the oversized atlas unchanged",
    )
    parser.add_argument(
        "--no-resume", action="store_true", help="rerun stages even if keys match"
    )
    parser.add_argument(
        "--fail-after",
        type=int,
        default=None,
        help="interrupt assembly after N files (resume testing only)",
    )
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        description="Total Overhaul Mobile: reproducible local build converter",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")

    build = sub.add_parser(
        "build", help="run inventory, config, textures, atlas and assembly"
    )
    _add_build_options(build, include_stage=False)

    stage = sub.add_parser("stage", help="run one diagnostic stage and stop")
    _add_build_options(stage, include_stage=True)

    verify = sub.add_parser(
        "verify", help="compare a payload tree against its final manifest exactly"
    )
    verify.add_argument("--bundle", required=True, type=Path)
    verify.add_argument("--json", action="store_true")

    deploy = sub.add_parser(
        "deploy", help="explicit transfer of an assembled bundle (ADB backend required)"
    )
    deploy.add_argument("--bundle", required=True, type=Path)
    deploy.add_argument("--config", type=Path, help="TOML configuration file")
    deploy.add_argument("--serial", help="explicit device serial or ip:port")
    deploy.add_argument(
        "--adb",
        nargs="+",
        metavar="COMMAND",
        help="adb command tokens (default: adb); extra tokens support wrappers",
    )
    deploy.add_argument(
        "--verification",
        choices=("sizes", "full"),
        help="sizes (default) or opt-in full SHA-256 readback",
    )
    deploy.add_argument("--reserve-gib", type=float, help="device free-space reserve")
    deploy.add_argument(
        "--replace-recognized",
        action="store_true",
        help="allow replacing a recognized installation after confirmation",
    )
    deploy.add_argument(
        "--game-root",
        help="absolute device game root that contains the scoped target (default: target parent)",
    )
    deploy.add_argument(
        "--apply", action="store_true", help="transfer files; without it only the local plan runs"
    )
    deploy.add_argument(
        "--dry-run",
        action="store_true",
        help="contact the selected device for preflight only; write nothing",
    )
    deploy.add_argument(
        "--verify-only",
        action="store_true",
        help="re-verify an existing journal without pushing files",
    )
    deploy.add_argument(
        "--wsa-test-identity",
        action="store_true",
        help=(
            "test-only: derive a scoped identity from a verified WSA guest at "
            "127.0.0.1:58526 when ro.serialno is empty"
        ),
    )
    deploy.add_argument("--json", action="store_true")

    audit = sub.add_parser(
        "audit",
        help="produce a static compatibility clearance (basis: static, not runtime verification)",
    )
    audit.add_argument("--config", type=Path, help="TOML configuration file")
    audit.add_argument("--out", required=True, type=Path, help="clearance output path")
    audit.add_argument("--json", action="store_true")

    clean = sub.add_parser(
        "clean", help="list or remove non-current stage directories under the output root"
    )
    clean.add_argument("--config", type=Path, help="TOML configuration file")
    clean.add_argument("--staging", type=Path, help="output staging root")
    clean.add_argument(
        "--stale",
        action="store_true",
        help="list non-current stage directories (the default clean operation)",
    )
    clean.add_argument(
        "--yes", action="store_true", help="remove the listed directories"
    )
    clean.add_argument("--json", action="store_true")
    return parser


def _overrides(args: argparse.Namespace) -> dict[str, Any]:
    values = {
        "output.staging": getattr(args, "staging", None),
        "layout.target_root": getattr(args, "target_root", None),
        "build.encoder": getattr(args, "encoder", None),
        "build.atlas_policy": getattr(args, "atlas_policy", None),
    }
    return {key: value for key, value in values.items() if value is not None}


def _print_build(result: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result.to_json(), indent=2, ensure_ascii=False))
        return
    print(f"out_root: {result.out_root}")
    for stage, info in result.stages.items():
        print(f"  {stage}: key {info['key'][:16]} ({'resumed' if info['resumed'] else 'ran'})")
    if result.bundle_dir is not None:
        print(f"bundle: {result.bundle_dir}")
        print(f"payload: {result.payload_root}")
        print(f"final manifest: {result.final_manifest}")
        print(f"payload digest: {result.payload_digest}")
        print(f"files: {result.files}  bytes: {result.bytes}")
    elif result.payload_root is not None:
        print(f"payload: {result.payload_root}")
    for warning in result.warnings:
        print(f"  warning: {warning}")
    for limitation in result.limitations:
        print(f"  limitation: {limitation}")
    print("transfer performed: no")
    print("runtime verified: no")


def _cmd_build(args: argparse.Namespace, *, through: str | None) -> int:
    try:
        config = load_config(args.config, _overrides(args))
        result = run_build(
            config,
            through=through,
            resume=not args.no_resume,
            fail_after=args.fail_after,
        )
    except (ConfigError, BuildError, OSError) as exc:
        if args.json:
            print(
                json.dumps(
                    {"status": "error", "error": str(exc), "code": getattr(exc, "code", None)},
                    indent=2,
                )
            )
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2
    _print_build(result, args.json)
    return 0


def _rows_from_manifest(path: Path) -> list[FinalRow]:
    rows: list[FinalRow] = []
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                rows.append(FinalRow(**json.loads(line)))
    return rows


def _cmd_verify(args: argparse.Namespace) -> int:
    manual_path = args.bundle / "manual-transfer.json"
    manifest_path = args.bundle / "final-manifest.jsonl"
    try:
        if not manual_path.is_file() or not manifest_path.is_file():
            raise ManifestError(
                "bundle_missing", f"{args.bundle} has no manual transfer bundle"
            )
        manual = read_json(manual_path)
        rows = _rows_from_manifest(manifest_path)
        result = verify_payload(str(manual["payload_root"]), rows)
        status = 0
    except (ManifestError, OSError, ValueError, KeyError) as exc:
        result = {"error": str(exc)}
        status = 1
    payload = {
        "schema": "verify-result-1",
        "bundle": str(args.bundle),
        "status": "pass" if status == 0 else "fail",
        **result,
    }
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    elif status == 0:
        print(f"pass: {result['files']} files, {result['bytes']} bytes exactly match")
    else:
        print(f"error: {result['error']}", file=sys.stderr)
    return status


def _cmd_audit(args: argparse.Namespace) -> int:
    try:
        config = load_config(args.config)
        result = generate_clearance(config, args.out)
    except (ConfigError, ClearanceError, OSError) as exc:
        if args.json:
            print(
                json.dumps(
                    {"status": "error", "error": str(exc), "code": getattr(exc, "code", None)},
                    indent=2,
                )
            )
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(
            json.dumps(
                {
                    "schema": "tom-audit-result-1",
                    "path": str(result.path),
                    "item_count": result.item_count,
                    "verified_count": result.verified_count,
                    "blocked_count": result.blocked_count,
                    "unknown_count": result.unknown_count,
                    "warning_count": result.warning_count,
                    "sha256": result.sha256,
                },
                indent=2,
            )
        )
    else:
        print(f"clearance: {result.path}")
        print("basis: static check, not runtime verification")
        print(
            f"items: {result.item_count} (verified {result.verified_count}, "
            f"blocked {result.blocked_count})"
        )
        print(f"unknowns: {result.unknown_count}  warnings: {result.warning_count}")
        print(f"sha256: {result.sha256}")
    return 0


def _deploy_progress(event: Any) -> None:
    print(
        f"batch {event.batch_index + 1}/{event.batch_total}: "
        f"{event.files_done}/{event.files_total} files, "
        f"{event.bytes_done}/{event.bytes_total} bytes",
        file=sys.stderr,
        flush=True,
    )


def _deploy_config(args: argparse.Namespace) -> Any:
    overrides = {
        "deploy.adb": getattr(args, "adb", None)[0]
        if getattr(args, "adb", None)
        else None,
        "deploy.serial": getattr(args, "serial", None),
        "deploy.verification": getattr(args, "verification", None),
        "deploy.device_reserve_gib": getattr(args, "reserve_gib", None),
    }
    return load_config(args.config, overrides)


def _confirm(message: str) -> bool:
    """Prompt on stderr so ``--json`` stdout stays machine-readable."""

    print(message + " [y/N] ", end="", file=sys.stderr, flush=True)
    try:
        answer = input()
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}


def _cmd_deploy(args: argparse.Namespace) -> int:
    if args.apply and args.dry_run:
        print("error: --apply and --dry-run are mutually exclusive", file=sys.stderr)
        return 2
    try:
        plan = plan_deploy(args.bundle)
        if not (args.apply or args.dry_run or args.verify_only):
            payload = plan.to_json()
            if args.json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            else:
                print(f"dry run (local only): {len(plan.files)} files, {plan.bytes} bytes")
                print(f"target: {plan.target_root}")
                print(f"game root: {plan.game_root}")
                if plan.config_root:
                    print(f"config root: {plan.config_root}")
                print("no transport was contacted; pass --apply to transfer")
            return 0

        config = _deploy_config(args)
        serial = str(config.require("deploy.serial"))
        adb = tuple(args.adb) if args.adb else (
            (str(config.require("deploy.adb")),)
            if config.get("deploy.adb")
            else ("adb",)
        )
        verification = str(config.get("deploy.verification") or "sizes")
        reserve_gib = float(config.get("deploy.device_reserve_gib") or 0.0)
        transport = config.get("deploy.transport")
        result = deploy_bundle(
            args.bundle,
            serial=serial,
            adb_command=adb,
            verification=verification,
            reserve_bytes=int(reserve_gib * 1024**3),
            replace_recognized=args.replace_recognized,
            transport=str(transport) if transport else None,
            dry_run=args.dry_run,
            verify_only=args.verify_only,
            game_root=args.game_root,
            confirm=_confirm if args.replace_recognized else None,
            progress=None if args.json else _deploy_progress,
            wsa_test_identity=args.wsa_test_identity,
        )
    except (ConfigError, DeployError, OSError, ValueError) as exc:
        if args.json:
            print(
                json.dumps(
                    {
                        "status": "error",
                        "error": str(exc),
                        "code": getattr(exc, "code", None),
                    },
                    indent=2,
                )
            )
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result.to_json(), indent=2, ensure_ascii=False))
    else:
        print(f"route: {result.route}")
        print(f"target: {result.target}")
        print(f"game root: {result.game_root}")
        print(f"files planned: {result.files_planned}  bytes: {result.bytes_planned}")
        print(f"files pushed: {result.files_pushed}  skipped: {result.files_skipped}")
        print(f"transfer complete: {result.transfer_complete}")
        print(f"verification requested: {result.verification_requested}")
        print(f"verification achieved: {result.verification_achieved}")
        if result.config_root:
            print(f"config root: {result.config_root}")
        print(f"journal: {result.journal}")
        if result.dry_run:
            print("dry run: no files were written to the device")
        elif result.verify_only:
            print("verify-only: no files were pushed")
        print("runtime verified: no")
    if result.cancelled or (not result.transfer_complete and not result.dry_run):
        return 1
    return 0


def _cmd_clean(args: argparse.Namespace) -> int:
    try:
        config = load_config(args.config, _overrides(args))
        out_root = Path(str(config.require("output.staging"))).expanduser().resolve()
        repo = find_git_root(out_root)
        if repo is not None and repo in out_root.parents:
            raise ConfigError(f"refusing to clean inside a Git repository: {out_root}")
        engine = StageEngine(out_root, src_root=None, resume=True)
        candidates = engine.clean_candidates()
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    payload = {
        "staging": str(out_root) if "out_root" in locals() else None,
        "candidates": [str(item) for item in candidates],
        "removed": [],
    }
    if args.yes:
        for item in candidates:
            engine.remove(item)
            payload["removed"].append(str(item))
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for item in candidates:
            print(("removed: " if args.yes else "stale: ") + str(item))
        if not candidates:
            print("no stale stage directories")
        elif not args.yes:
            print("pass --yes to remove these directories")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    if args.command == "build":
        return _cmd_build(args, through=None)
    if args.command == "stage":
        return _cmd_build(args, through=args.stage)
    if args.command == "verify":
        return _cmd_verify(args)
    if args.command == "audit":
        return _cmd_audit(args)
    if args.command == "deploy":
        return _cmd_deploy(args)
    if args.command == "clean":
        return _cmd_clean(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
