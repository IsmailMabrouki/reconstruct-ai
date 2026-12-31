# Changelog

Notable changes are recorded here. This project is pre-1.0; interfaces may change.

## Unreleased

- Added read-only unreachable Git blob discovery, historical path mapping, and explicit exact-byte export with size and overwrite safeguards.

- Added a user guide with recovery workflows, command examples, agent prompts, and limitations.
- Added CI compile checks and explicit CLI smoke checks.
- Added CI, Python, license, and repository-star badges to the README.
- Added issue forms, a pull-request template, and Dependabot updates for GitHub Actions.

- Clarified the evidence-first, read-only-first recovery workflow.
- Hardened the helper's manifest validation, path containment, and symlink checks.
- Added automated tests for secret exclusions, snapshot manifests, dry-run behavior, restore backups, and unsafe paths.
- Added GitHub Actions testing on Python 3.10–3.13.
- Added contributor guidance, security policy, roadmap, and recovery report template.
