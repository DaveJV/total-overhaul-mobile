"""Packaging workstream: dry-run staging plans, integrity checks, transfer.

This package consumes the inventory manifest v1.1 contract
(``docs/contract.md``) and never mutates the source profile.  Device transfer
is implemented over the user's own adb client with explicit USB or wireless
route selection, a manifest-backed plan and a resumable, verified journal; the
alpha tests exercise it against a synthetic adb only.

Policy fixed by ``docs/design.md`` and the packaging brief:

* target layer directories come verbatim from mobile-config's
  ``target.layout.mappings``; packaging never flattens or reorders them;
* desktop engine ``resources/vfs`` / ``resources/vfs-mw`` assets and PC builtin
  scripts are excluded and never transferred;
* whole BSA archives are copied byte-for-byte; no member extraction or repack;
* an ``effective`` manifest winner never authorizes omission by itself;
* shadow omission remains a dry-run conditional projection; no omission is
  applied until target-filesystem and both-engine lookup proof exists;
* unresolved target-fold collisions, unknown compatibility and unknown target
  filesystem behavior are blockers;
* the budget target is 40-50 GiB and the hard cap is measured free space minus
  a 10 GiB reserve;
* transfer is restricted to the exact configured game root, requires an
  explicitly selected device route, and is keyed to device identity;
* mutable staging outputs are independent copies, never source hardlinks; the
  local finalizer may hardlink immutable, verified staged textures instead of
  duplicating the texture tier, and reports that mode in its final manifest;
* local assembly is not deployment clearance; compatibility and device blockers
  remain separate;
* staging must live outside the repository.
"""

__version__ = "0.1.0"

from .model import Blocker, PlanEntry, StagingPlan

__all__ = ["Blocker", "PlanEntry", "StagingPlan", "__version__"]
