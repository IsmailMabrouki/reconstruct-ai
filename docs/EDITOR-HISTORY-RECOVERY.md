# Editor local-history recovery

Editor history is an independent recovery source. It can contain useful file versions that were never committed to Git, but its retention and coverage are limited. Treat it as evidence to inspect and compare—not as a command to overwrite the damaged project.

This guide covers the built-in local history in Visual Studio Code and JetBrains IDEs. Third-party editor-history extensions may use different formats and locations; do not assume their data is interchangeable.

## First: preserve the incident state

1. Stop agents, formatters, cleanup tasks, and other processes that may continue changing the project.
2. Record the project root, current Git status, current commit, affected paths, and approximate incident window.
3. Create a separate backup or Reconstruct AI snapshot before experimenting. Keep it outside the project.
4. Do not clear editor caches, invalidate IDE caches, uninstall/reinstall the editor, or update the IDE while investigating. Some editor history is stored in cache/system directories and may be removed during upgrades or cleanup.
5. Prefer the editor's own history UI for discovery. Do not edit, rename, or delete files in its private history store.

## Visual Studio Code: built-in Local History

VS Code's Timeline view can show both Git history and Local History. Local History entries contain saved file contents; availability depends on the setting and file-size/exclusion limits.

### Find a previous version

1. Open the affected file, or select its containing folder in the Explorer if the file was deleted.
2. Open **View → Open View… → Timeline** (or locate Timeline in the Explorer).
3. In the Timeline filter, enable **Local History**. Disable **Git History** temporarily if it makes the entries harder to distinguish.
4. Select entries around the last known-good time and inspect their diffs against the current file or the previous entry.
5. For a deleted file, use the Timeline's **… → Local History: Find Entry to Restore** action and select the matching entry.
6. Recover into a separate recovery directory or duplicate worktree first. Compare the recovered bytes with the current project and other candidate sources before applying anything.

Do not assume every save was captured. Check these settings in the active VS Code profile:

- `workbench.localHistory.enabled` — whether local history is enabled (documented default: `true`).
- `workbench.localHistory.maxFileSize` — maximum file size recorded (documented default: 256 KB).
- `workbench.localHistory.maxFileEntries` — maximum entries retained per file (documented default: 50).
- `workbench.localHistory.exclude` — glob patterns excluded from history.
- `workbench.localHistory.mergeWindow` — interval in which additional changes can be merged into the latest entry.

Settings can differ by profile, workspace, and version. Inspect the settings actually active for the affected workspace. A missing entry is not proof that the file never existed.

VS Code's **Settings Sync local backups** are for synchronized settings/data categories, not a substitute for source-file Local History. Do not mistake those backups for a code recovery source.

Official references:
- [VS Code user interface: Timeline and Local History](https://code.visualstudio.com/docs/editing/getting-started/userinterface)
- [VS Code Settings Sync backups](https://code.visualstudio.com/docs/configure/settings-sync)

## JetBrains IDEs: Local History

JetBrains Local History records meaningful project changes independently of Git. It can include external file-system changes and can recover deleted files by inspecting the parent directory's history.

### Find a previous version

1. In the Project tool window, right-click the affected file and choose **Local History → Show History**.
2. For a deleted file, right-click the parent directory (or a higher containing directory) and choose **Local History → Show History**.
3. Inspect revisions and diffs around the incident window. Search within the history dialog when a distinctive fragment is known.
4. Prefer extracting only the needed fragment or creating a patch. Avoid reverting an entire file or directory when later valid work may be present.
5. For multi-file recovery, inspect the folder/project history and identify each required path separately.
6. Apply recovered content in an isolated directory or worktree, then compare and validate it before requesting approval to replace project files.

### Preserve the underlying store

JetBrains stores Local History as binary data under the IDE's system directory, in the `LocalHistory` subdirectory. The default system-directory roots documented by JetBrains are:

- Windows: `%LOCALAPPDATA%\JetBrains\<product><version>\LocalHistory`
- macOS: `~/Library/Caches/JetBrains/<product><version>/LocalHistory`
- Linux: `~/.cache/JetBrains/<product><version>/LocalHistory`

The system directory can be changed with the IDE's `idea.system.path` property. Do not assume the default path is active; inspect the IDE configuration when necessary.

If a preservation copy of the private store is needed, close the IDE cleanly first, then copy the entire relevant `LocalHistory` directory to a separate evidence location. Preserve the original directory untouched. Do not attempt to decode or modify its internal binary files with ad-hoc scripts.

JetBrains documents a default retention period of five working days; the retention period and maximum store size are configurable. Local History may also be cleared during IDE upgrades. Therefore, inspect it promptly and do not treat its absence as proof that no earlier version existed.

Official references:
- [JetBrains Local History: recovery, retention, and storage location](https://www.jetbrains.com/help/idea/local-history.html)
- [JetBrains IDE system directories](https://www.jetbrains.com/help/idea/directories-used-by-the-ide-to-store-settings-caches-plugins-and-logs.html)

## Evaluate an editor-history candidate

For every candidate revision, record:

- Editor and profile/product version.
- Original project/path association, if visible.
- Timestamp and event label, while treating timestamps as supporting evidence rather than proof.
- Whether the candidate is a full file, fragment, patch, or directory state.
- Exact content hash after exporting it to an isolated path.
- Differences from the current file, Git candidates, snapshots, and known-good behavior.
- Whether the version predates the regression and still matches current interfaces, schemas, and dependencies.

A candidate is not trustworthy merely because it is older or appears immediately before the incident. It may already contain the regression, omit later valid work, or belong to another project copy. Compare competing versions and preserve unrelated changes.

## Agent behavior and safety rules

When investigating editor history, a coding agent should:

1. Ask which editor/profile was used only if that information is not available from the incident context.
2. Give the user exact UI navigation for the relevant editor; do not claim to have inspected a local editor store unless the user provided access and the inspection actually occurred.
3. Avoid guessing undocumented storage formats or writing a parser for private binary data.
4. Never clear caches, change retention settings, reinstall the editor, or modify private history stores during recovery.
5. Keep exported candidates outside the active project and calculate hashes before comparison.
6. Label editor-history content as historical evidence, not automatically as a known-good implementation.
7. Present the proposed file-level diff, provenance, confidence, validation plan, and rollback plan before applying anything.

Reconstruct AI does not currently parse VS Code or JetBrains private history stores automatically. This guide provides manual discovery and safe recovery procedures; automatic editor-history adapters remain future work.
