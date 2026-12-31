# Roadmap

This roadmap describes intended work, not current capabilities.

## v0.2 — Safety and reproducibility
- Automated tests for snapshot, compare, restore, path traversal, symlinks, and secret exclusions.
- CI across supported Python versions.
- Explicit recovery evidence ledger and structured final report.
- Synthetic incident fixtures that contain no real user data.

## v0.3 — Git-aware diagnostics
- Read-only diagnostics for path history, branches, tags, stashes, reflog, and unreachable objects.
- Candidate inventory with commit identifiers and provenance.
- No automatic pruning, reset, or history rewriting.

## v0.4 — Project-aware reconstruction
- Stack-aware validation guidance for Python, Node, JVM, .NET, and mobile projects.
- Interface, dependency, schema, and generated-code consistency checks.
- Patch-level reconstruction with evidence references and confidence labels.

## v1.0 — Stable release criteria
- Documented compatibility, threat model, and supported agent installation paths.
- Safety-critical test coverage and security review.
- Reproducible evaluation on synthetic and permissioned damaged-project fixtures.
- Owner-approved license and release policy.
