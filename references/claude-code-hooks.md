# Automatic checkpoints with Claude Code

Reconstruct AI includes a Claude Code `PreToolUse` adapter that creates an external project snapshot before supported write-capable tools run.

## What it protects

The example matcher covers:

- `Edit`, `Write`, `MultiEdit`, and `NotebookEdit` file-editing tools.
- `Bash`, because shell commands can modify files through scripts, formatters, generators, package tools, and other subprocesses.

Bash is intentionally checkpointed even when a particular command appears read-only. Reliably classifying arbitrary shell commands as safe or mutating is not possible with a simple string matcher. This conservative choice can create more snapshots than strictly necessary.

The hook finds the enclosing Git root from the event's working directory. If no Git root is found, it uses the working directory itself.

## Install

1. Ensure Python 3.10+ is installed and available as `python`.
2. Use the absolute path to this repository's `scripts/hooks/pre_edit_snapshot.py`.
3. Merge the contents of [claude-code-hooks.example.json](claude-code-hooks.example.json) into your Claude Code settings file. Add the `PreToolUse` entry to any existing hooks; do not overwrite unrelated settings or hooks.
4. Restart or reload Claude Code if required by your version.
5. Test with a disposable project and verify that a new snapshot appears outside the project before an Edit or Bash action.

Example command (replace the path with the actual absolute path):

```json
{
  "type": "command",
  "command": "python /absolute/path/to/reconstruct-ai/scripts/hooks/pre_edit_snapshot.py",
  "timeout": 120
}
```

On Windows, use a command that resolves to Python 3.10+ on your machine, for example `py -3` followed by the quoted absolute script path if `python` is not available.

## Failure behavior

The hook exits with code 2 if it cannot parse the event or create the checkpoint. Claude Code treats this as a blocking hook error, so the pending matched tool call should not proceed without a successful checkpoint. This is deliberately fail-closed: a full disk, inaccessible backup directory, or snapshot error can block editing. Resolve the error or deliberately disable the hook before continuing.

The hook emits a short confirmation containing the snapshot path and eligible file count. It does not print file contents.

## Snapshot location

Snapshots are stored outside the project by default:

- Windows: `%LOCALAPPDATA%/reconstruct-ai/snapshots/<project-id>/`
- macOS: `~/Library/Application Support/reconstruct-ai/snapshots/<project-id>/`
- Linux: `$XDG_STATE_HOME/reconstruct-ai/snapshots/<project-id>/`, or `~/.local/state/reconstruct-ai/snapshots/<project-id>/`

Set `RECONSTRUCT_AI_SNAPSHOT_HOME` to a dedicated directory or mounted volume to place project snapshots elsewhere. A distinct 16-character hash of the resolved project path separates projects.

The snapshot is outside the project folder, but the default is still on the same machine and usually the same physical drive. It protects against accidental project-directory deletion, not drive failure, malware, or loss of the whole machine. For stronger protection, set `RECONSTRUCT_AI_SNAPSHOT_HOME` to a separately backed-up volume.

## Scope and limitations

- This first adapter targets Claude Code's `PreToolUse` event only. It is not a universal agent-hook integration.
- The hook scans and hashes the eligible project before each matched tool call, but stores only new unique content blobs. Repeated identical content is deduplicated across snapshots. Large repositories or frequent Bash calls can still add read/hash latency. The store has no automatic retention or garbage collection; monitor disk usage and preserve the store.
- Common generated directories, symlinks, and heuristic secret-file patterns are excluded by the snapshot engine. These filters are not a complete secret detector.
- Concurrent external processes can still modify files while a snapshot is being copied. Treat snapshots as best-effort checkpoints, not atomic filesystem transactions.
- Snapshots do not capture every filesystem attribute, ACL, extended attribute, or open-but-unsaved editor buffer.
- The hook protects only tool calls matched by the configured matcher. Add and test other tool names only when their event semantics are understood.

Use a separate backup strategy for important work. See [helper usage](helper-usage.md) for CAS snapshots, multi-file restore previews, external transaction backups, and the remaining crash-atomicity limitation.
