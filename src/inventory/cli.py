"""Module-local command line for the inventory workstream.

The repository root CLI is integration-owned; this entry point stays inside
``src/inventory`` and only performs read-only analysis.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .analyze import analyze, write_outputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="inventory", description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze_parser = subparsers.add_parser("analyze", help="read-only inventory of a profile")
    analyze_parser.add_argument("--config-dir", required=True, type=Path)
    analyze_parser.add_argument("--results-dir", required=True, type=Path)
    analyze_parser.add_argument(
        "--base-config",
        type=Path,
        default=None,
        help="installation openmw.cfg loaded before the user config (optional)",
    )
    analyze_parser.add_argument(
        "--tree-root",
        type=Path,
        default=None,
        help="optional mod-tree root for unreferenced-file accounting",
    )
    analyze_parser.add_argument(
        "--no-content-hash",
        action="store_true",
        help="skip SHA-256 of resolved content files",
    )

    args = parser.parse_args(argv)
    if args.command == "analyze":
        result = analyze(
            args.config_dir,
            results_dir=args.results_dir,
            base_config=args.base_config,
            tree_root=args.tree_root,
            hash_content=not args.no_content_hash,
        )
        written = write_outputs(result, args.results_dir)
        payload = {
            "manifest": written["manifest"],
            "manifest_rows": written["manifest_rows"],
            "summary": written["summary"],
            "report": written["report"],
            "blockers": [
                {"code": blocker.code, "detail": blocker.detail}
                for blocker in result.blockers
            ],
        }
        print(json.dumps(payload, indent=2))
        return 0 if not result.blockers else 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
