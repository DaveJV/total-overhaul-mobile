"""Total Overhaul Mobile command package.

The repository is mid-migration: existing workstream modules still live at the
``src`` top level.  This package owns the root CLI and the resumable build
pipeline; the stage/key helpers here are intentionally dependency-free so the
integrator can move them into the shared ``core`` namespace later.
"""

__version__ = "0.1.0a1"
