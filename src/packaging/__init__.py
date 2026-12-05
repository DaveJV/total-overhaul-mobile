"""Packaging workstream: dry-run staging plans, integrity checks, transfer.

This package consumes the inventory manifest v1.1 contract
(``docs/contract.md``) and never mutates the source profile.  It has no
deployment path: device transfer is implemented against an explicit mock
transport only, and actual deployment is refused.

Policy fixed by ``docs/design.md`` and the packaging brief:

* whole BSA archives are copied byte-for-byte; no member extraction or repack;
* an ``effective`` manifest winner never authorizes omission by itself;
* every omission needs explicit plugin-reference and target-filesystem proofs;
* unresolved target-fold collisions, unknown compatibility and unknown target
  filesystem behavior are blockers;
* the budget target is 40-50 GiB and the hard cap is measured free space minus
  a 10 GiB reserve;
* mutable outputs are independent copies, never source hardlinks.
"""

__version__ = "0.1.0"

from .model import Blocker, PlanEntry, StagingPlan

__all__ = ["Blocker", "PlanEntry", "StagingPlan", "__version__"]
