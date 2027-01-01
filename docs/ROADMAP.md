# Roadmap

This roadmap describes intended work, not current capabilities.

## v0.2 — Safety and reproducibility
- [x] Automated tests for snapshot, compare, restore, path traversal, symlinks, and secret exclusions.
- [x] External-by-default snapshots with per-project storage separation and configurable backup root.
- [x] First Claude Code pre-tool hook adapter for file edits and terminal commands.
- [x] Content-addressed incremental/deduplicated snapshots with per-file SHA-256 manifests.
- [x] Multi-file restore preview, external pre-restore backups, and rollback journal (sequential, not crash-atomic).
- [x] User-invoked undo for a completed restore, with whole-transaction preflight, backup verification, and post-restore edit protection.
- [x] Preview-first snapshot retention and safe garbage collection with writer locking; storage quotas remain deferred.
- [x] CI across supported Python versions.
- [x] Explicit recovery evidence ledger and structured final report.
- [x] Synthetic incident fixtures that contain no real user data.
- [x] Vendor-neutral agent evaluation instructions and evidence-based scoring rubric.

## v0.3 — Git-aware diagnostics and agent protection (in progress)
- [x] Read-only path history, reflog, and unreachable-object inventory.
- [x] Read-only branch, tag, stash, and remote-tracking candidate summaries (no remote fetch or URL disclosure).
- [x] Unreachable blob inventory with object IDs, sizes, and historical paths from unreachable commits.
- [x] Explicit exact-blob export to a new isolated path, with size limits and overwrite protection.
- [x] Bounded commit comparison, ancestry metadata, path provenance, and safe text previews (read-only).
- [x] No automatic pruning, reset, or history rewriting.

## v0.4 — Recovery-source integrations
- [x] VS Code Timeline / Local History discovery and recovery guidance (manual UI workflow; no private-store parser).
- [x] JetBrains Local History discovery and recovery guidance (manual UI workflow; no private-store parser).
- [ ] Additional agent hook adapters with documented event guarantees.
- [x] Explainable path-specific Git candidate triage across local/remote-tracking branches, tags, and stashes; optional exact-blob matching to an explicitly supplied known-good ref. Review ordering is not a trust score.
- [x] Read-only Git bisect range planning with explicit known-good/known-bad boundaries and bounded commit-count estimates.\n- [ ] Isolated Git bisect execution with explicit test-command approval; no active-working-tree checkout.

## v0.5 — Project-aware reconstruction
- Stack-aware validation guidance for Python, Node, JVM, .NET, and mobile projects.
- Interface, dependency, schema, and generated-code consistency checks.
- Patch-level reconstruction with evidence references and confidence labels.

## v1.0 — Stable release criteria
- Documented compatibility, threat model, and supported agent installation paths.
- Safety-critical test coverage and security review.
- Reproducible evaluation on synthetic and permissioned damaged-project fixtures.
- Owner-approved license and release policy.
