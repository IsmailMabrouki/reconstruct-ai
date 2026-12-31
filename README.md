# Reconstruct AI

Reconstruct AI is a recovery-focused coding-agent skill for diagnosing and repairing damaged software projects after accidental deletion, overwrites, broken AI edits, failed refactors, corruption, or missing source files.

## What it does

- Inspects Git history, branches, tags, reflogs, snapshots, backups, and surviving project evidence.
- Prefers exact restoration over speculative reconstruction.
- Reconstructs missing code from tests, interfaces, documentation, callers, and related artifacts when exact recovery is unavailable.
- Repairs integration and validates the recovered project with builds and tests.
- Works in an isolated recovery workspace and requires approval before applying changes.
- Protects secrets and reports the provenance and confidence of recovered files.

## Repository layout

- `SKILL.md` — agent workflow and operating rules.
- `scripts/reconstruct.py` — dependency-free helper for inspection, snapshots, comparison, and guarded single-file restoration.
- `references/helper-usage.md` — helper command reference.
- `TEST-PLAN.md` — manual and automated validation plan.
- `LICENSE.txt` — provisional proprietary evaluation notice; replace with a reviewed license before redistribution.

## Safety

The helper defaults to read-only operations. Applying a restore requires an explicit `--apply` flag and creates a backup of the destination first. Review all proposed changes before applying them. Never overwrite the only remaining copy of project data.

## Status

Version 0.1.0 — evaluation release. The workflow and helper are intended for review and testing; validate them against representative repositories before production use.
