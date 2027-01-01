# User guide

Reconstruct AI is a recovery workflow for developers and coding agents. It helps investigate damaged projects, recover exact historical code where possible, reconstruct missing code from evidence, and validate the result.

It is not a replacement for Git, backups, or a tested disaster-recovery plan.

## Choose the right mode

| Situation | Start with | Expected result |
|---|---|---|
| A file disappeared or was overwritten | Diagnose / Git audit | Candidate history and recovery sources |
| A recent change broke behavior | Diagnose / Repair | Smallest fix with regression tests |
| No original source can be found | Reconstruct | Clearly labelled inferred implementation |
| Several files or systems are affected | Full recovery | Isolated recovery plan and validation report |
| You only need a snapshot comparison | Helper: snapshot / compare | File-level added, modified, and missing lists |

## Recommended workflow

1. Freeze risky activity. Stop cleanup scripts, formatters, migrations, or agents that may overwrite evidence.
2. Preserve the current state. Commit or make a separate backup when appropriate. Do not overwrite the only copy.
3. Run read-only triage. Inspect Git status, current commit, branches, tags, stashes, reflogs, recent history, and project structure.
4. Search exact recovery sources first. Check known-good commits, remote refs, release artifacts, editor history, backups, and snapshots.
5. Work in isolation. Use a separate worktree or recovery directory. Keep the original working tree intact.
6. Reconstruct only what is missing. Use callers, tests, interfaces, schemas, docs, and neighboring code as evidence. Mark inferred code as inferred.
7. Validate incrementally. Run focused tests first, then type checks, builds, integration tests, and smoke tests.
8. Review before applying. Inspect the full diff, source provenance, confidence, validation evidence, and rollback plan.
9. Apply only approved changes. Preserve pre-apply state and verify the final diff.

## Use the Python helper

Requires Python 3.10+ and Git for the git-audit command. No third-party Python packages are required.

From the repository root:

```bash
python scripts/reconstruct.py inspect --project .
python scripts/reconstruct.py snapshot --project .  # legacy full-copy snapshot
python scripts/reconstruct.py snapshot-cas --project .  # deduplicated content-addressed snapshot
python scripts/reconstruct.py restore-cas --project . --snapshot SNAPSHOT_ID  # multi-file dry-run
python scripts/reconstruct.py snapshot --project . --output ../reconstruct-snapshots
python scripts/reconstruct.py compare --project . --snapshot ../reconstruct-snapshots/snapshot-TIMESTAMP
python scripts/reconstruct.py git-audit --project . --file src/module.py
python scripts/reconstruct.py git-candidates --project . --file src/module.py --incident-ref HEAD
python scripts/reconstruct.py restore --project . --snapshot PATH_TO_SNAPSHOT --file src/module.py
# Only after reviewing the dry-run and approving:
python scripts/reconstruct.py restore --project . --snapshot PATH_TO_SNAPSHOT --file src/module.py --apply
```

For a path-specific shortlist across local branches, remote-tracking refs, tags, and stashes, use `git-candidates`. You can optionally pass `--known-good-ref` when you have already identified a known-good commit/tag. Its review groups are explainable evidence cues, not a trust score; inspect diffs and validate behavior before selecting any candidate. See [helper usage](../references/helper-usage.md#compare-git-recovery-candidates).

## Automatic protection before AI edits

For Claude Code, configure the included `PreToolUse` hook to checkpoint before file-editing tools and Bash commands. This also protects against many changes made by terminal commands rather than direct editor tools.

Follow [the Claude Code hook setup](../references/claude-code-hooks.md) and merge the [example settings entry](../references/claude-code-hooks.example.json) into your existing settings. Test it in a disposable project before relying on it.

The hook is deliberately conservative: every matched Bash call creates a checkpoint, including commands that turn out to be read-only. It hashes eligible files but stores only new unique content blobs, reusing unchanged content across checkpoints. A failed checkpoint blocks the matched tool call. Snapshots are outside the project by default but usually remain on the same machine/drive; configure `RECONSTRUCT_AI_SNAPSHOT_HOME` for a separately backed-up volume. This is not a substitute for remote backups.

For a multi-file restore, use `restore-cas` first without `--apply` to review every target. Add `--apply` only after approval. The helper stages and verifies all blobs, backs up existing targets outside the project, and attempts rollback if a detected replacement error occurs. Replacements are sequential, not crash-atomic. See [helper usage](../references/helper-usage.md) for details.

### Interpreting git-audit

- Path history lists commits/reflog-visible history that touched the requested path.
- Reflog entries may expose prior local HEAD positions even after branch movement.
- Unreachable objects are Git objects not reachable from current refs according to the selected git fsck invocation. Some may be irrelevant; some may contain recoverable commits, trees, or blobs.
- The audit only inventories object IDs. It does not extract, write, or restore object contents. Inspect candidates in a separate clone or worktree and verify provenance before recovery.

Git may not retain deleted data indefinitely. Reflogs expire and unreachable objects can be pruned. Do not run garbage collection or pruning while investigating a loss.

### Editor local history

When a file was edited but never committed, inspect the editor's own history before concluding that no exact source exists. Follow the [VS Code and JetBrains local-history recovery guide](EDITOR-HISTORY-RECOVERY.md). It explains safe UI discovery, retention limits, preserving the private store, and exporting candidates into an isolated recovery area. Reconstruct AI does not currently parse either editor's private history format automatically.

## Example prompts for a coding agent

**Read-only diagnosis**

> Use the Reconstruct AI workflow to investigate why src/module.py disappeared. Do not edit files. Preserve the current working tree, inspect Git history and recovery sources, and report exact candidate commits or backups with confidence.

**Safe recovery plan**

> Find the closest known-good implementation of the payment validation module. Compare it with current work, identify later changes that must be preserved, and propose an isolated recovery patch. Do not apply or commit anything yet.

**Reconstruction when exact recovery fails**

> The original implementation cannot be found. Reconstruct the smallest compatible replacement using current call sites, tests, schemas, and neighboring modules. Label assumptions, add regression tests, and validate the affected flows. Keep changes isolated and show me the diff before applying.

## What a good recovery report includes

- Incident scope and preserved baseline.
- Files restored exactly, reconstructed, unresolved, or intentionally untouched.
- Recovery source identifiers (commit SHA, snapshot, artifact, or evidence).
- Confidence and assumptions per file.
- Exact validation commands and observed results.
- Remaining risks and a rollback plan.
- Explicit approval status.

## Important limitations

- Snapshot secret filtering excludes common credential names and key-file suffixes, but remains heuristic; inspect snapshots before sharing.
- The helper currently restores one file at a time and does not resolve semantic merge conflicts.
- Git audit does not extract unreachable object contents.
- No automatic filesystem-journal, editor-history, cloud-backup, or binary-format recovery is provided by the helper.
- Recovery cannot be guaranteed when all copies and history have been permanently removed.
- Do not point it at production data or run generated commands against production systems without a separate approved plan.


## Planning a regression bisect

When a regression is bounded by a user-confirmed last known-good commit and first known-bad commit, run `git-bisect-plan` to validate ancestry and estimate the search size. This is a read-only planning command: it does not check out commits, start Git bisect, create a worktree, or run project tests. A later execution workflow must isolate checkout state from the active working tree and require explicit approval of a reviewed, side-effect-safe test command.
