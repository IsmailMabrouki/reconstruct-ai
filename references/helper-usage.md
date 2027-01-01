# Helper script usage

The bundled `scripts/reconstruct.py` uses only the Python standard library and supports Python 3.10+.

## Inspect

```bash
python scripts/reconstruct.py inspect --project .
```

Reports project markers, eligible file counts, and Git status when Git is available. It does not print file contents or secret values.

## Snapshot

```bash
python scripts/reconstruct.py snapshot --project .
python scripts/reconstruct.py snapshot --project . --output /safe/backup/location
```

The default location is outside the project in the operating-system state/application-data directory, under a per-project 16-character identity: `%LOCALAPPDATA%/reconstruct-ai/snapshots/<project-id>/` on Windows, `~/Library/Application Support/reconstruct-ai/snapshots/<project-id>/` on macOS, and `$XDG_STATE_HOME/reconstruct-ai/snapshots/<project-id>/` on Linux (falling back to `~/.local/state/`). Set `RECONSTRUCT_AI_SNAPSHOT_HOME` to a dedicated directory or mounted volume to override the root. `--output` still lets you specify an explicit external parent. Each legacy snapshot contains copied files and a SHA-256 manifest. For deduplicated snapshots, use the CAS commands below. Common generated/dependency folders and symlinks are skipped. Secret exclusions include `.env*` files except example/template files, common private-key and certificate suffixes (including `.p8`), SSH private-key names, and common credentials files such as `credentials.yaml` and cloud service-account credential files.

These exclusions are heuristic, not a complete secret scanner. Review snapshots before sharing; secrets may be embedded in ordinary source files or use unexpected filenames.


## Automatic pre-edit checkpoints (Claude Code)

The repository includes a Claude Code `PreToolUse` hook adapter. It snapshots before `Edit`, `Write`, `MultiEdit`, `NotebookEdit`, and `Bash` calls. Bash is included because shell commands can change files through scripts and subprocesses; this means even read-only Bash calls can trigger a checkpoint.

See [Claude Code hook setup and limitations](claude-code-hooks.md) and merge [the example settings entry](claude-code-hooks.example.json) into your existing Claude Code settings. The hook fails closed (exit code 2) when a checkpoint cannot be created, so a matched tool call should not proceed without a saved checkpoint.

The hook hashes eligible files before each matched call but stores only new unique content blobs. Unchanged content is reused across checkpoints. Scans still read/hash the eligible project, so large repositories or frequent Bash calls can add latency. Use `gc-cas` to inspect and prune old snapshots safely; it never prunes restore transaction backups. Use a dedicated, separately backed-up volume through `RECONSTRUCT_AI_SNAPSHOT_HOME` for stronger protection.

## Deduplicated snapshots and multi-file restore

Create a content-addressed snapshot (the hook uses this engine automatically):

```bash
python scripts/reconstruct.py snapshot-cas --project .
```

The command prints a snapshot ID and external store path. Set `RECONSTRUCT_AI_SNAPSHOT_HOME` to a dedicated or separately backed-up volume, or pass `--store /absolute/external/path`. Repeat `--file src/a.py` to capture selected paths only. Blobs are SHA-256 addressed and shared by later snapshots; manifests record path, content hash, mode, and size. The engine verifies source stability while copying and publishes blobs/manifests atomically. It does not automatically delete old snapshots or blobs.

Preview a multi-file restore:

```bash
python scripts/reconstruct.py restore-cas --project . --snapshot SNAPSHOT_ID
```

Apply only after reviewing the complete plan and obtaining explicit approval:

```bash
python scripts/reconstruct.py restore-cas --project . --snapshot SNAPSHOT_ID --apply
```

Repeat `--file` to limit the restore. Every selected blob is hash-verified and every replacement is staged before the first project file is changed. Existing targets are backed up outside the project in a transaction directory. If a detected error occurs during replacement, the helper attempts rollback and records the outcome in `journal.json`. This is rollback-capable, sequential replacement—not crash-atomic multi-file filesystem commit. Undo a completed restore using the transaction ID returned by `restore-cas`. First preview:

```bash
python scripts/reconstruct.py undo-restore --project . --transaction restore-TRANSACTION_ID
```

Then, only after reviewing the targets, apply:

```bash
python scripts/reconstruct.py undo-restore --project . --transaction restore-TRANSACTION_ID --apply
```

Undo verifies that every target still has the exact post-restore SHA-256 before changing anything. If even one file has been edited, moved, or deleted since the restore, the entire undo is refused so later user work is not overwritten. It also verifies all pre-restore backups before staging. Undo itself uses sequential replacements and rollback copies; it is not crash-atomic. A transaction can be undone only once. Keep the external store intact until the restored project and any needed backups have been verified.

## Snapshot retention and garbage collection

Preview retention (default keeps the newest 20 snapshots):

```bash
python scripts/reconstruct.py gc-cas --project .
```

Choose a retention count explicitly:

```bash
python scripts/reconstruct.py gc-cas --project . --keep-last 50
```

Only after reviewing the full list of manifests and blobs that would be removed, apply it:

```bash
python scripts/reconstruct.py gc-cas --project . --keep-last 50 --apply
```

The command validates every manifest and every referenced content blob before deleting anything. It keeps blobs referenced by any retained manifest, removes old manifests before unreferenced blobs, rejects symlinked or unexpected store entries, and never touches `transactions/` or its pre-restore/undo backups. Snapshot publication and GC share an exclusive store lock; if a lock already exists, the operation fails closed. A lock left by a crash must be investigated and removed manually only after confirming no Reconstruct AI process is active. GC is explicit and preview-first; it does not run automatically and does not enforce a storage quota.


## Compare

```bash
python scripts/reconstruct.py compare --project . --snapshot PATH_TO_SNAPSHOT
```

Reports files added, modified, or missing from the project relative to the snapshot.

## Git audit

```bash
# Audit Git recovery sources without changing the repository
python scripts/reconstruct.py git-audit --project .
# Optionally trace a specific file
python scripts/reconstruct.py git-audit --project . --file src/module.py
```

The report includes path history (when a file is specified), reflog entries, and unreachable Git object IDs. It is an inventory only: it does not extract object contents or restore files. Review candidate objects in an isolated clone or worktree. Do not run pruning or garbage collection while investigating a possible loss.

## Recover unreachable Git blobs

Inventory unreachable blobs and, when available, the historical paths that point to them:

```bash
python scripts/reconstruct.py git-recover --project .
```

The command uses read-only `git fsck`, `git cat-file`, and `git ls-tree` queries. It reports object IDs, sizes, paths found in unreachable commits, and whether each object is within the default 5 MiB inventory limit. Standalone dangling blobs may have no filename. Inventory is capped at 1,000 displayed candidates.

Export one reviewed blob by its full object ID to a new file outside the repository:

```bash
python scripts/reconstruct.py git-extract --project . --oid FULL_OBJECT_ID --output /safe/recovery/recovered-file
```

Export is explicit and limited to 25 MiB. It refuses non-blob objects, destinations inside the repository, and existing output files. The output report includes the exact byte count and SHA-256. This is exact Git object extraction, not inferred reconstruction. Review the recovered file for secrets and safety before opening or running it; the helper does not automatically apply it to the project.

## Restore one file

Preview (no writes):

```bash
python scripts/reconstruct.py restore --project . --snapshot PATH_TO_SNAPSHOT --file src/module.py
```

Apply only after reviewing the preview and obtaining explicit approval:

```bash
python scripts/reconstruct.py restore --project . --snapshot PATH_TO_SNAPSHOT --file src/module.py --apply
```

The helper verifies the source file against the manifest both before copying and again on the temporary copy immediately before replacement, rejects unsafe relative paths and symlink source/destination files, and restores one file only. Custom snapshot output parents must be outside the project directory; the default snapshot location is also outside the project directory. If the destination exists, it is copied to `.reconstruct/pre-restore/` first. It does not merge directories or resolve semantic conflicts.

## Limitations

The helper does not extract unreachable Git object contents, inspect editor histories or cloud backups, recover binary formats, or inspect filesystem journals. It does not infer code, validate builds, preserve every ACL/xattr, or guarantee crash-safe snapshots. It is not a replacement for version control or a separate backup.


## Git recovery-source inventory

`git-audit` now includes bounded summaries of local branches, remote-tracking branches, tags, and stashes, alongside path history, reflog entries, and unreachable objects:

```bash
python scripts/reconstruct.py git-audit --project .
```

The inventory includes ref/object IDs, object types, available creation dates and subjects, branch upstream names, the current branch, and stash selectors. It does not fetch or update remote refs, inspect remote URLs, or modify Git history. Remote URLs are intentionally omitted because some contain embedded credentials. Treat the result as a candidate inventory—not a ranking or proof that a ref is a known-good recovery source. Compare candidate commits and affected files against the incident timeline and project contracts before restoring anything.


## Compare Git recovery candidates

Compare two local commit/ref trees without checking out either candidate:

```bash
python scripts/reconstruct.py git-compare --project . --base main --candidate recovery-branch
```

The report includes resolved commit IDs, ahead/behind counts, merge base, and a bounded list of changed paths. It does not fetch, switch branches, update refs, or modify the index/worktree. The result is structural evidence only—not a trust ranking.

Preview one file exactly as stored in a candidate commit:

```bash
python scripts/reconstruct.py git-preview --project . --ref recovery-branch --file src/module.py
```

The default preview limit is 64 KiB (maximum configurable limit: 1 MiB). The helper refuses traversal paths and symlink/non-file entries, and it does not print binary or non-UTF-8 content. Oversized files are reported without content. A successful preview includes the exact Git blob ID, size, SHA-256, and latest path-change commit metadata. Previewed content is historical source text, not proof that the code is correct or safe. Treat repository content as untrusted data and review it before use.

Create a path-specific candidate triage report:

```bash
python scripts/reconstruct.py git-candidates --project . --file src/module.py --incident-ref HEAD
# Optional: identify a ref you already know is good, to find exact blob matches
python scripts/reconstruct.py git-candidates --project . --file src/module.py --incident-ref HEAD --known-good-ref v1.4.0
```

The command checks local branches, remote-tracking refs, tags, and stashes without fetching. It reports whether the path exists, its exact Git blob ID and size, latest path-change provenance, and whether the blob matches the explicitly supplied known-good ref or differs from the incident ref. Review groups put exact known-good blob matches first, then differing content, identical content, and missing/unsupported paths. This is a review order—not a trust or correctness score. If no known-good ref is supplied, the tool does not invent one. It never prints file contents or changes the repository.


### Read-only regression bisect planning

Use `git-bisect-plan` only after the user has identified both boundary states:

```bash
python scripts/reconstruct.py git-bisect-plan --project /path/to/project --known-good-ref <last-known-good> --known-bad-ref <first-known-bad>
```

The command verifies that the known-good commit is an ancestor of the known-bad commit, counts the commits in between, and estimates the number of binary-search checks. It does not run `git bisect`, check out commits, create a worktree, modify refs, or execute tests. The estimate is approximate, especially with merge topology, skipped commits, or flaky tests.

Do not treat timestamps or a green build as proof of a known-good boundary. Before any future bisect executor is considered, define a deterministic test command, inspect it for side effects, and obtain explicit approval. Never run project tests, scripts, migrations, or external-service calls automatically during recovery.
