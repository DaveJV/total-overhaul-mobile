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

from .batch import BatchWorker, LayerLayout, OutputOverride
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

    stage_parser = subparsers.add_parser(
        "stage", help="materialise the full tier for every loose texture row"
    )
    stage_parser.add_argument("--manifest", required=True, type=Path)
    stage_parser.add_argument(
        "--layout",
        required=True,
        type=Path,
        help="mobile-config config-plan.json providing target layer mappings",
    )
    stage_parser.add_argument("--staging", required=True, type=Path)
    stage_parser.add_argument("--results-dir", required=True, type=Path)
    stage_parser.add_argument("--tier", type=int, default=1024)
    stage_parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="optional JSON semantic suffix/protection override",
    )
    stage_parser.add_argument(
        "--override",
        type=Path,
        default=None,
        help="optional JSON single-asset pre-validated output overrides",
    )
    stage_parser.add_argument("--min-free-gib", type=float, default=10.0)
    stage_parser.add_argument("--progress-every", type=int, default=2000)
    stage_parser.add_argument(
        "--no-resume", action="store_true", help="re-stage rows that already have records"
    )
    stage_parser.add_argument(
        "--no-resume-hash",
        action="store_true",
        help="resume on size/mtime only instead of re-reading every output hash",
    )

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
    if args.command == "stage":
        config = SemanticConfig.load(args.config) if args.config else DEFAULT_CONFIG
        layout = LayerLayout.from_plan(args.layout)
        overrides = OutputOverride.load(args.override) if args.override else {}
        worker = BatchWorker(
            args.manifest,
            layout,
            args.staging,
            args.results_dir,
            tier=args.tier,
            config=config,
            overrides=overrides,
            resume=not args.no_resume,
            verify_resume_hashes=not args.no_resume_hash,
            min_free_bytes=int(args.min_free_gib * 1024**3),
            progress_every=args.progress_every,
        )
        summary = worker.run()
        print(
            json.dumps(
                {
                    "staging": summary["staging_dir"],
                    "summary": str(args.results_dir / "batch-summary.json"),
                    "worker_manifest": summary["worker_manifest"],
                    "staged_rows": summary["coverage"]["staged_rows"],
                    "row_output_bytes": summary["storage"]["row_output_bytes"],
                    "errors": summary["errors"]["count"],
                    "validation_failures": summary["validation"]["failure_count"],
                },
                indent=2,
            )
        )
        return (
            0
            if summary["errors"]["count"] == 0
            and summary["validation"]["failure_count"] == 0
            else 2
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
