"""Packaging CLI: dry-run plan only, plus an explicit deployment refusal.

The root CLI is integration-owned, so this module is runnable directly:
``python -m total_overhaul_mobile.packaging plan ...``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .assembler import StagingRefused, assemble
from .budget import GIB, BudgetPolicy
from .gates import CompatibilityClearance, TargetFilesystem
from .model import StagingPlan
from .omissions import AuthorizationBook
from .plan import PlanRequest, build_plan
from .report import write_outputs


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m total_overhaul_mobile.packaging",
        description="Total Overhaul Mobile packaging (dry run only)",
    )
    parser.add_argument("--version", action="version", version="0.1.0")
    sub = parser.add_subparsers(dest="command", required=True)

    plan = sub.add_parser("plan", help="build a dry-run staging plan")
    plan.add_argument("--manifest", required=True, type=Path)
    plan.add_argument("--order", required=True, type=Path)
    plan.add_argument(
        "--layout",
        "--config-plan",
        dest="layout",
        required=True,
        type=Path,
        help="config-plan.json from mobile-config (target.layout.mappings)",
    )
    plan.add_argument("--serial", required=True)
    plan.add_argument(
        "--free-bytes",
        required=True,
        type=int,
        help="measured free space on the target volume, refreshed by the caller",
    )
    plan.add_argument("--measured-at", required=True)
    plan.add_argument("--target-gib", type=float, default=50.0)
    plan.add_argument("--target-min-gib", type=float, default=40.0)
    plan.add_argument("--reserve-gib", type=float, default=10.0)
    plan.add_argument("--target-fs", type=Path)
    plan.add_argument("--compatibility", type=Path)
    plan.add_argument("--authorizations", type=Path)
    plan.add_argument("--transform-root", type=Path)
    plan.add_argument(
        "--transform-results",
        type=Path,
        help="validated worker result JSONL keyed by asset_id",
    )
    plan.add_argument(
        "--no-verify-transform-hashes",
        action="store_true",
        help="skip source/output hash recheck of worker result records",
    )
    plan.add_argument(
        "--projection",
        type=Path,
        help="optional transform projection JSONL (for example texture-plan.jsonl)",
    )
    plan.add_argument("--projection-tier", default="1024")
    plan.add_argument("--allow-absolute-transform-outputs", action="store_true")
    plan.add_argument(
        "--verify-hashes", choices=("none", "manifest", "all"), default="manifest"
    )
    plan.add_argument("--overhead-bytes", type=int, default=0)
    plan.add_argument("--out", required=True, type=Path)
    plan.add_argument("--json", action="store_true", help="print the plan JSON")

    stage = sub.add_parser(
        "stage", help="dry-run or apply local staging from a saved plan"
    )
    stage.add_argument("--plan", required=True, type=Path)
    stage.add_argument("--staging-root", required=True, type=Path)
    stage.add_argument(
        "--apply",
        action="store_true",
        help="write files; requires a plan with no blockers",
    )
    stage.add_argument("--free-bytes", type=int)
    stage.add_argument("--reserve-gib", type=float, default=0.0)
    stage.add_argument("--fail-after", type=int)
    stage.add_argument("--out", type=Path)

    deploy = sub.add_parser(
        "deploy", help="refused: actual deployment is not implemented"
    )
    deploy.add_argument("--serial", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "deploy":
        print(
            "Refused: actual deployment is disabled. Packaging has no real ADB "
            "transport; integrator approval and device evidence are required.",
            file=sys.stderr,
        )
        return 2

    if args.command == "stage":
        return _stage(args)

    if args.free_bytes < 0:
        print("Refused: free-bytes must be a measured non-negative value", file=sys.stderr)
        return 2
    policy = BudgetPolicy(
        target_min_bytes=int(args.target_min_gib * GIB),
        target_max_bytes=int(args.target_gib * GIB),
        reserve_bytes=int(args.reserve_gib * GIB),
        measured_free_bytes=args.free_bytes,
        measured_at=args.measured_at,
    )
    target = (
        TargetFilesystem.load(args.target_fs)
        if args.target_fs
        else TargetFilesystem.unknown()
    )
    compatibility = (
        CompatibilityClearance.load(args.compatibility)
        if args.compatibility
        else None
    )
    authorizations = (
        AuthorizationBook.load(args.authorizations)
        if args.authorizations
        else AuthorizationBook.empty()
    )
    request = PlanRequest(
        manifest_path=args.manifest,
        order_path=args.order,
        device_serial=args.serial,
        layout_path=args.layout,
        policy=policy,
        target_filesystem=target,
        compatibility=compatibility,
        authorizations=authorizations,
        transform_root=args.transform_root,
        transform_results_path=args.transform_results,
        verify_transform_hashes=not args.no_verify_transform_hashes,
        projection_path=args.projection,
        projection_tier=args.projection_tier,
        allow_absolute_transform_outputs=args.allow_absolute_transform_outputs,
        verify_hashes=args.verify_hashes,
        overhead_bytes=args.overhead_bytes,
    )
    plan = build_plan(request)
    paths = write_outputs(plan, args.out)
    if args.json:
        print(json.dumps(plan.to_json(), ensure_ascii=False, indent=2))
    else:
        print(f"status: {plan.status}")
        print(f"entries: {len(plan.entries)}")
        print(f"target_root: {plan.target_root or 'unset'}")
        print(f"required_bytes: {plan.required_bytes}")
        if plan.projection.get("projected_bytes"):
            print(f"projected_bytes: {plan.projection['projected_bytes']}")
        print(f"blockers: {len(plan.blockers)}")
        print(f"report: {paths['report']}")
    return 0 if plan.deployable else 1


def _stage(args: argparse.Namespace) -> int:
    if not args.plan.is_file():
        print(f"Refused: plan does not exist: {args.plan}", file=sys.stderr)
        return 2
    try:
        plan = StagingPlan.from_json(
            json.loads(args.plan.read_text(encoding="utf-8"))
        )
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        print(f"Refused: cannot load plan: {exc}", file=sys.stderr)
        return 2
    if args.free_bytes is not None and args.free_bytes < 0:
        print("Refused: free-bytes must be non-negative", file=sys.stderr)
        return 2
    if args.apply and plan.blockers:
        codes = ", ".join(sorted({blocker.code for blocker in plan.blockers}))
        print(
            f"Refused: plan has blockers and cannot be staged: {codes}",
            file=sys.stderr,
        )
        return 2
    try:
        result = assemble(
            plan,
            args.staging_root,
            dry_run=not args.apply,
            allow_write=args.apply,
            fail_after=args.fail_after,
            free_bytes=args.free_bytes,
            reserve_bytes=int(args.reserve_gib * GIB),
        )
    except StagingRefused as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 2
    payload = result.to_json()
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(f"dry_run: {result.dry_run}")
    print(f"staging_root: {result.staging_root}")
    print(f"copied: {result.copied}")
    print(f"skipped: {result.skipped}")
    print(f"bytes_copied: {result.bytes_copied}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
