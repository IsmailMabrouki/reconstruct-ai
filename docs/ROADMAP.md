# Roadmap

This roadmap describes intended work, not current capabilities.

## v0.2 — Safety and reproducibility
- [x] Automated tests for snapshot, compare, restore, path traversal, symlinks, and secret exclusions.
- [x] CI across supported Python versions.
- [x] Explicit recovery evidence ledger and structured final report.
- [x] Synthetic incident fixtures that contain no real user data.
- [x] Vendor-neutral agent evaluation instructions and evidence-based scoring rubric.

## v0.3 — Git-aware diagnostics (in progress)
- [x] Read-only path history, reflog, and unreachable-object inventory.
- [ ] Branch, tag, stash, and remote candidate summaries.
- [x] Unreachable blob inventory with object IDs, sizes, and historical paths from unreachable commits.
- [x] Explicit exact-blob export to a new isolated path, with size limits and overwrite protection.
- [ ] Richer commit provenance and safe content previews.
- [x] No automatic pruning, reset, or history rewriting.

## v0.4 — Project-aware reconstruction
- Stack-aware validation guidance for Python, Node, JVM, .NET, and mobile projects.
- Interface, dependency, schema, and generated-code consistency checks.
- Patch-level reconstruction with evidence references and confidence labels.

## v1.0 — Stable release criteria
- Documented compatibility, threat model, and supported agent installation paths.
- Safety-critical test coverage and security review.
- Reproducible evaluation on synthetic and permissioned damaged-project fixtures.
- Owner-approved license and release policy.
