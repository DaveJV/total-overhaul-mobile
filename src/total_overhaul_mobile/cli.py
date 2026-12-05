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
    deploy.add_argument("--serial", help="explicit device serial")
    deploy.add_argument(
        "--apply", action="store_true", help="contact the transport; without it this is a dry run"
    )
    deploy.add_argument(
        "--mock-root",
        type=Path,
        help="mock transport root (testing only; never a device)",
    )
    deploy.add_argument("--reserve-gib", type=float, default=1.0)
    deploy.add_argument("--json", action="store_true")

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


def _cmd_deploy(args: argparse.Namespace) -> int:
    try:
        plan = plan_deploy(args.bundle)
        if not args.apply:
            payload = plan.to_json()
            if args.json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            else:
                print(f"dry run: {len(plan.files)} files, {plan.bytes} bytes")
                print(f"target: {plan.target_root}")
                print("no transport was contacted; pass --apply to transfer")
            return 0
        result = deploy_bundle(
            args.bundle,
            serial=args.serial,
            mock_root=args.mock_root,
            reserve_bytes=int(args.reserve_gib * 1024**3),
        )
    except (DeployError, OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"status": "error", "error": str(exc)}, indent=2))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"completed: {result['completed']}  skipped: {result['skipped']}")
        print(f"journal: {result['journal']}")
        print("transfer completion is not runtime verification")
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
    if args.command == "deploy":
        return _cmd_deploy(args)
    if args.command == "clean":
        return _cmd_clean(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
