"""Backward-compatible module alias for the root CLI.

The installable entry point is ``total_overhaul_mobile.cli:main``.  This shim
keeps ``python -m cli`` and the pre-migration test import working until the
integrator completes the namespace move.
"""

from total_overhaul_mobile.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
