# Reconstruct AI — MVP test plan

Before public/commercial release, test in disposable fixture projects only.

## Minimum scenarios
1. Git repo with a known-good commit and a later broken edit.
2. File deleted after a snapshot.
3. File overwritten after a snapshot.
4. Entire source folder partially missing.
5. No Git history and no snapshot, but tests and call sites survive.
6. Broken dependency lockfile or build configuration.
7. Secrets in `.env` and private-key files (verify no contents are printed).
8. Symlink pointing outside project (verify it is skipped).
9. Restore path traversal attempt such as `../../outside.txt` (must be rejected).
10. Restore existing file without `--apply` (must be dry-run).
11. Restore with `--apply` (must create pre-restore backup).
12. Project with large generated directories (verify exclusions).

## Release gate
- Helper passes all safety tests.
- Skill consistently starts with read-only triage.
- No destructive command is issued without approval.
- Reconstructed code is labeled separately from exact restoration.
- Build/test evidence is included in every recovery report.
- Test across at least two coding agents and three project stacks.
