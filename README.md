# Reconstruct AI

[![CI](https://github.com/IsmailMabrouki/reconstruct-ai/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/IsmailMabrouki/reconstruct-ai/actions/workflows/tests.yml)
[![CodeQL](https://github.com/IsmailMabrouki/reconstruct-ai/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/IsmailMabrouki/reconstruct-ai/actions/workflows/codeql.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: Proprietary](https://img.shields.io/badge/license-proprietary-lightgrey.svg)](LICENSE.txt)
[![GitHub stars](https://img.shields.io/github/stars/IsmailMabrouki/reconstruct-ai?style=social)](https://github.com/IsmailMabrouki/reconstruct-ai/stargazers)

**Evidence-first recovery for damaged software projects.**

Reconstruct AI is a coding-agent skill and small Python helper for investigating missing, deleted, overwritten, corrupted, or broken project files—including regressions caused by AI edits and failed refactors.

It prioritizes exact recovery from trustworthy history, isolates reconstruction work, verifies changes, and requires approval before applying recovery to the active project.

## Capabilities

- Read-only incident triage and project inventory.
- Recovery-source investigation: Git history, branches, tags, stashes, reflogs, backups, editor history, CI artifacts, and surviving code references.
- Exact file restoration where reliable source material exists.
- Evidence-based reconstruction when original source is unavailable.
- Integration repair across imports, interfaces, schemas, dependencies, and build configuration.
- Focused and full validation with an evidence/provenance report.
- Read-only Git recovery audit for path history, reflogs, and unreachable objects.
- Explainable, path-specific Git candidate triage across local branches, remote-tracking refs, tags, and stashes; optional exact-blob matching to a user-identified known-good ref.
- Unreachable Git blob inventory with historical path mapping and explicit exact-byte export to a new file outside the repository.
- External-by-default content-addressed snapshots with SHA-256 manifests and a configurable backup root; unchanged file contents are deduplicated across checkpoints.
- Claude Code pre-tool checkpoints before file edits and Bash commands, including terminal-driven changes, using the incremental content store.
- Multi-file restore previews, external pre-restore backups, rollback journals, and guarded undo of completed restores.
- Manual recovery guidance for VS Code Timeline / Local History and JetBrains Local History, with explicit limits on private-store parsing.

## Quick start

Python 3.10+ is required for the helper. It uses only the standard library.

```bash
# Inspect without printing file contents
python scripts/reconstruct.py inspect --project .

# Create a filtered snapshot outside the project by default
python scripts/reconstruct.py snapshot --project .

# Or choose a snapshot parent outside the project
python scripts/reconstruct.py snapshot --project . --output /safe/backup/location

# Create a deduplicated snapshot and note the printed snapshot ID
python scripts/reconstruct.py snapshot-cas --project .

# Preview a multi-file restore from that snapshot
python scripts/reconstruct.py restore-cas --project . --snapshot SNAPSHOT_ID

# Apply only after reviewing and approving the complete plan
python scripts/reconstruct.py restore-cas --project . --snapshot SNAPSHOT_ID --apply

# Preview a guarded undo using the transaction ID printed by restore-cas
python scripts/reconstruct.py undo-restore --project . --transaction restore-TRANSACTION_ID

# Apply only after reviewing the undo plan
python scripts/reconstruct.py undo-restore --project . --transaction restore-TRANSACTION_ID --apply

# Compare the current project with a legacy full-copy snapshot
python scripts/reconstruct.py compare --project . --snapshot PATH_TO_SNAPSHOT

# Audit Git history, reflogs, and unreachable objects without changing the repo
python scripts/reconstruct.py git-audit --project . --file src/module.py

# Triage candidate versions of one affected file (review groups are not trust scores)
python scripts/reconstruct.py git-candidates --project . --file src/module.py --incident-ref HEAD

# Inventory unreachable Git blobs and their historical paths
python scripts/reconstruct.py git-recover --project .

# Export one reviewed blob by full object ID to a new file outside the repo
python scripts/reconstruct.py git-extract --project . --oid FULL_OBJECT_ID --output /safe/recovery/recovered-file

# Preview a single-file restore (dry-run by default)
python scripts/reconstruct.py restore --project . --snapshot PATH_TO_SNAPSHOT --file src/module.py

# Apply only after reviewing and approving the exact change
python scripts/reconstruct.py restore --project . --snapshot PATH_TO_SNAPSHOT --file src/module.py --apply
```

When applying, an existing destination is copied to `.reconstruct/pre-restore/` before replacement. The helper rejects path traversal and symlink source/destination files.

## Automatic checkpoints with Claude Code

See [Claude Code hook setup](references/claude-code-hooks.md) and [the example settings entry](references/claude-code-hooks.example.json). The adapter checkpoints before Edit/Write/MultiEdit/NotebookEdit and Bash tool calls. It hashes eligible files but stores only new unique content blobs, reusing unchanged content across checkpoints. It fails closed if a checkpoint cannot be created. First-time scans still read the project, and automatic retention is not yet implemented.

## How to use Reconstruct AI

Read the [User Guide](docs/USER-GUIDE.md) for the recommended recovery process, helper command examples, agent prompts, interpretation of Git audit results, and limitations. For editor-held versions that were never committed, see the [Editor Local-History Recovery Guide](docs/EDITOR-HISTORY-RECOVERY.md). Start with read-only diagnosis; preserve the project; work in isolation; and review the diff before applying changes.

## Install as an agent skill

Copy `SKILL.md` and `references/` into the skill directory supported by your coding agent, then follow that agent's current installation instructions. The workflow is tool-agnostic; it is not tied to a particular model or vendor.

## Safety principles

1. Preserve the current state before experimenting.
2. Prefer evidence-backed exact recovery over inference.
3. Work in an isolated recovery area.
4. Make the smallest change that restores intended behavior.
5. Never silently overwrite user work.
6. Protect credentials and personal/production data.
7. Report uncertainty and observed validation results honestly.

**Important:** secret-file exclusions are heuristic. Review snapshots before sharing; secrets can be embedded in ordinary files or stored under unexpected names. Keep a separate, trusted backup.

## Agent evaluation suite

The vendor-neutral recovery evaluation suite lives in [evals/](evals/README.md). It generates four disposable Git scenarios covering AI-induced regressions, exact deleted-file recovery, evidence-based reconstruction, and competing historical implementations. Each scenario has a separate evaluator answer key and a weighted scoring rubric. Generate a fresh run with `python evals/build_cases.py /tmp/reconstruct-ai-evals-run-001`; never expose the evaluator keys to the agent being tested. See [evaluation instructions](evals/README.md) and [scoring rubric](evals/SCORING.md).

## Development and tests

```bash
python -m unittest discover -s tests -v
python scripts/reconstruct.py --help
```

GitHub Actions runs the unit suite on Python 3.10–3.13.

## Current status

Pre-1.0 development. The helper provides project inspection, external-by-default full-copy snapshots, content-addressed deduplicated snapshots, SHA-256 verification, guarded single-file restoration, rollback-capable multi-file restoration with guarded undo, read-only Git auditing, unreachable blob inventory, and explicit exact-byte blob export. A Claude Code adapter creates content-addressed external checkpoints before matched file-editing and Bash tool calls. Exports are written to new paths outside the repository and are never automatically applied. The agent workflow provides broader investigation and evidence-based reconstruction guidance. It does not perform filesystem forensics, reconstruct binary files, or generate missing code. Those tasks are performed through the agent workflow and appropriate project tools.

See the [User Guide](docs/USER-GUIDE.md), [roadmap](docs/ROADMAP.md), [test plan](TEST-PLAN.md), and [recovery report template](docs/RECOVERY-REPORT-TEMPLATE.md).

## License

The repository currently has a provisional proprietary evaluation notice. No open-source or commercial redistribution rights are granted by that notice. The owner should choose and review a final license before any public or commercial release.


### Plan a regression bisect

After confirming both boundary commits, use `git-bisect-plan` to validate the range and estimate the search effort without checkout or test execution. See the [helper usage guide](references/helper-usage.md#read-only-regression-bisect-planning).
