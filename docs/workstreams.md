# Six parallel agent workstreams

Use one isolated Git worktree/branch per agent. Independent review uses a separate reviewer. No agent touches other workstreams or source game/mod files. Report concrete evidence, test commands, blockers and commits; do not claim device success without testing. Read docs/design.md and AGENTS.md first.

| Branch | Ownership | Deliverable |
|---|---|---|
| inventory | src/total_overhaul_mobile/inventory/, tests/inventory/, schemas/ | Config parser, VFS/archive semantics audit, inventory/manifest schema, measured size report |
| textures | src/total_overhaul_mobile/textures/, tests/textures/ | DDS/image classification, safe resize/compression candidates, validated transforms, quality and savings reports |
| media | src/total_overhaul_mobile/media/, tests/media/ | Codec inventory, safe media optimization with decode/timing checks |
| compatibility | src/total_overhaul_mobile/compatibility/, tests/compatibility/ | Android build/version verification, plugin/Lua/shader/format compatibility audit with evidence |
| mobile-config | src/total_overhaul_mobile/mobile_config/, tests/mobile_config/ | Config rewriting, target presets, path/order validation, performance test protocol |
| packaging | src/total_overhaul_mobile/packaging/, tests/packaging/ | Staging assembler, space checks, resumable ADB deployment and integrity validation; dry run only |

Inventory owns the shared contract. Other agents use the documented v1 contract and synthetic fixtures; raise discrepancies rather than editing schema. Only integration owner changes root CLI, project-wide config and shared docs. Packaging can develop against fixture manifests now, but real packaging depends on all upstream gates. Compatibility and inventory can run read-only analysis immediately. Texture/media workers must not run bulk conversions before the budget and target formats are approved.

## Launch order after independent review
Phase 1: inventory and compatibility only. Acceptance: pinned engine evidence, VFS fixtures and real histogram; target capability matrix and explicit blockers. No actual device writes.
Gate: integrator records measured budget, supported target formats and schema acceptance.
Phase 2: textures, mobile-config, packaging in parallel. Media only if histogram warrants. Acceptance: texture semantic/format and decode tests, config order/path equivalence and target whitelist, package hash/resume/space tests with mock ADB; media decode/timing tests if enabled. Independent review for mobile-config and packaging. No deployment before release gates.
## Alpha release phase
Read [release-alpha.md](release-alpha.md). Integrator owns shared contracts and orchestration; separate ownership for transfer backend, build pipeline, and user-facing documentation. Review requirements before implementation. No real deployment in worker tests.

## Review handoff

Follow the mandatory review and test budget in AGENTS.md. Pass the reviewed commit, worker evidence, and exact blocker or acceptance criteria at every handoff. Reuse evidence and stop at a reproduced blocker; only the integrator runs the final full regression.

## Beta phase
Read [release-beta.md](release-beta.md). Five workstreams (W1a backend hooks, W1b clearance audit, GUI, Windows packaging, docs) with the owned paths, lanes and dependencies listed there. Owner decisions D1 to D5 are recorded before implementation starts; D1 is adopted and D5 stays open. One final integration gate; workers run focused tests only.
