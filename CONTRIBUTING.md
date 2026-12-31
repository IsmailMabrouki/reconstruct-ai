# Contributing

Thank you for helping improve Reconstruct AI. Recovery tooling must be conservative: correctness and data preservation are more important than convenience.

## Before opening a change

- Keep changes focused and explain the recovery/safety problem they address.
- Do not include real damaged-project contents, credentials, private keys, customer data, or production logs in issues, fixtures, or tests.
- Prefer synthetic fixtures that reproduce the behavior.
- Do not add dependencies unless there is a clear need and the trade-off is documented.

## Local checks

Use Python 3.10 or newer:

```bash
python -m unittest discover -s tests -v
python scripts/reconstruct.py --help
```

For helper changes, add tests for both the intended behavior and relevant unsafe inputs (for example path traversal, symlinks, malformed manifests, or overwrite handling).

## Recovery workflow changes

Changes to `SKILL.md` should preserve these invariants:

1. Read-only triage before edits.
2. Exact recovery preferred over inferred reconstruction.
3. Isolation and preservation of the current state.
4. Explicit approval before applying changes.
5. Honest provenance, confidence, and validation reporting.

## Pull requests

Describe the scenario, behavior change, safety implications, tests run, and any known limitations. Do not claim a test passed unless you ran it or CI reports success.
