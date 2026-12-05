# Six parallel agent workstreams

Use one isolated Git worktree/branch per agent. Independent review uses a separate reviewer. No agent touches other workstreams or source game/mod files. Report concrete evidence, test commands, blockers and commits; do not claim device success without testing. Read docs/design.md and AGENTS.md first.

| Branch | Ownership | Deliverable |
|---|---|---|
| inventory | src/inventory/, tests/inventory/, schemas/ | Config parser, VFS/archive semantics audit, inventory/manifest schema, measured size report |
| textures | src/textures/, tests/textures/ | DDS/image classification, safe resize/compression candidates, validated transforms, quality and savings reports |
| media | src/media/, tests/media/ | Codec inventory, safe media optimization with decode/timing checks |
| compatibility | src/compatibility/, tests/compatibility/ | Android build/version verification, plugin/Lua/shader/format compatibility audit with evidence |
| mobile-config | src/mobile_config/, tests/mobile_config/ | Config rewriting, target presets, path/order validation, performance test protocol |
| packaging | src/packaging/, tests/packaging/ | Staging assembler, space checks, resumable ADB deployment and integrity validation; dry run only |

Inventory owns the shared contract. Other agents use the documented v1 contract and synthetic fixtures; raise discrepancies rather than editing schema. Only integration owner changes root CLI, project-wide config and shared docs. Packaging can develop against fixture manifests now, but real packaging depends on all upstream gates. Compatibility and inventory can run read-only analysis immediately. Texture/media workers must not run bulk conversions before the budget and target formats are approved.
