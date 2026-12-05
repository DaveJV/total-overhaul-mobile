"""Module-local command line for the texture workstream.

The repository root CLI is integration-owned.  This entry point only builds a
read-only plan and writes results to the explicit directories supplied by the
caller.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .planner import DEFAULT_TIERS, build_plan, write_outputs
from .semantics import DEFAULT_CONFIG, SemanticConfig


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="textures", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan_parser = subparsers.add_parser("plan", help="build a read-only texture size plan")
    plan_parser.add_argument("--manifest", required=True, type=Path)
    plan_parser.add_argument("--results-dir", required=True, type=Path)
    plan_parser.add_argument(
        "--tier",
        action="append",
        type=int,
        dest="tiers",
        help="long-side tier; repeat for several (default: 1024)",
    )
    plan_parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="optional JSON semantic suffix/protection override",
    )
    plan_parser.add_argument(
        "--sample-staging",
        type=Path,
        default=None,
        help="explicit private staging directory for bounded transform samples",
    )
    plan_parser.add_argument("--sample-files", type=int, default=8)
    plan_parser.add_argument("--sample-bytes", type=int, default=16 * 1024 * 1024)
    plan_parser.add_argument("--sample-file-bytes", type=int, default=2 * 1024 * 1024)

    args = parser.parse_args(argv)
    if args.command == "plan":
        config = SemanticConfig.load(args.config) if args.config else DEFAULT_CONFIG
        result = build_plan(
            args.manifest,
            tiers=args.tiers or DEFAULT_TIERS,
            config=config,
            sample_staging=args.sample_staging,
            sample_max_files=args.sample_files,
            sample_max_bytes=args.sample_bytes,
            sample_max_file_bytes=args.sample_file_bytes,
        )
        written = write_outputs(result, args.results_dir)
        payload = {
            **written,
            "blockers": result.blockers,
            "warnings": result.warnings,
            "sample_validation": result.sample,
        }
        print(json.dumps(payload, indent=2))
        return 0 if not result.blockers else 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
