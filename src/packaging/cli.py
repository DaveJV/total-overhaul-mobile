"""Packaging CLI: dry-run plan only, plus an explicit deployment refusal.

The root CLI is integration-owned, so this module is runnable directly:
``python -m packaging plan ...``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .budget import GIB, BudgetPolicy
from .gates import CompatibilityClearance, TargetFilesystem
from .omissions import AuthorizationBook
from .plan import PlanRequest, build_plan
from .report import write_outputs


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m packaging",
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
    plan.add_argument("--allow-absolute-transform-outputs", action="store_true")
    plan.add_argument(
        "--verify-hashes", choices=("none", "manifest", "all"), default="manifest"
    )
    plan.add_argument("--overhead-bytes", type=int, default=0)
    plan.add_argument("--out", required=True, type=Path)
    plan.add_argument("--json", action="store_true", help="print the plan JSON")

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
        allow_absolute_transform_outputs=args.allow_absolute_transform_outputs,
        verify_hashes=args.verify_hashes,
        overhead_bytes=args.overhead_bytes,
    )
    plan = build_plan(request)
    paths = write_outputs(plan, args.out)
    if args.json:
        import json

        print(json.dumps(plan.to_json(), ensure_ascii=False, indent=2))
    else:
        print(f"status: {plan.status}")
        print(f"entries: {len(plan.entries)}")
        print(f"target_root: {plan.target_root or 'unset'}")
        print(f"required_bytes: {plan.required_bytes}")
        print(f"blockers: {len(plan.blockers)}")
        print(f"report: {paths['report']}")
    return 0 if plan.deployable else 1


if __name__ == "__main__":
    raise SystemExit(main())
