"""Windows GUI wizard for Total Overhaul Mobile (v0.2.0-beta, workstream W2).

This package is a front end only: it writes the same TOML configuration the
CLI reads and drives the existing pipeline/packaging backend through plain
callables.  ``model.py`` and ``validate.py`` import no GUI toolkit so they can
be exercised headlessly.  See docs/release-beta.md sections 3-7 for the
contract this package implements.
"""
