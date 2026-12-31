# Reconstruct AI — test plan

Run the automated helper tests with:

```bash
python -m unittest discover -s tests -v
```

The CI workflow compiles the Python sources, runs the same suite, and smoke-checks every CLI command on Python 3.10, 3.11, 3.12, and 3.13.

## Automated safety coverage

- Common secret filename and suffix exclusions.
- Safe relative paths; reject absolute paths and traversal.
- Snapshot contents and SHA-256 manifest.
- Dry-run restore leaves the project unchanged.
- Explicit restore creates a pre-restore backup before replacing a file.
- Reject symlink sources and destinations.
- Compare reports added and modified files.

## Manual recovery scenarios

1. Git repository with a known-good commit and a later broken edit.
2. File deleted after a snapshot.
3. File overwritten after a snapshot.
4. Source folder partially missing.
5. No Git history or snapshot, but tests and call sites survive.
6. Broken dependency lockfile or build configuration.
7. Secrets in environment and private-key files; inspect snapshot output before sharing.
8. Symlink pointing outside the project.
9. Restore path traversal attempt such as `../../outside.txt`.
10. Restore existing file without `--apply` (must remain dry-run).
11. Restore with `--apply` (must create a pre-restore backup).
12. Large generated/dependency directories (verify exclusions).

## Release gate

- Automated safety tests pass on the supported Python matrix.
- Skill starts with read-only triage and preserves the current state.
- No destructive command is issued as a recovery shortcut.
- Exact restoration and inferred reconstruction are labelled separately.
- Every recovery report includes provenance, confidence, and observed validation evidence.
- Test across at least two coding agents and three project stacks.
- Owner has selected and reviewed a final license.
