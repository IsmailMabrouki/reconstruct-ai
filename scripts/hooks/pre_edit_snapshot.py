#!/usr/bin/env python3
"""Claude Code PreToolUse adapter for Reconstruct AI snapshots.

The hook reads Claude Code's JSON event from stdin. It checkpoints the whole
project before supported write-capable tools, including Bash, so edits made by
terminal commands are covered. A failed checkpoint exits with code 2 to block
the pending tool call rather than silently proceed without protection.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from scripts.reconstruct import default_snapshot_parent  # noqa: E402
from scripts.snapshot_store import create_snapshot as create_cas_snapshot  # noqa: E402

MUTATING_TOOLS = {
    "Edit",
    "Write",
    "MultiEdit",
    "NotebookEdit",
    "Bash",
}


def find_project_root(cwd: str | Path) -> Path:
    """Use the enclosing Git root when available, otherwise the hook cwd."""
    current = Path(cwd).expanduser().resolve()
    if not current.is_dir():
        raise ValueError(f"Hook working directory does not exist: {current}")
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate
    return current


def handle_event(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Hook input must be a JSON object.")
    tool_name = payload.get("tool_name")
    if tool_name not in MUTATING_TOOLS:
        return {"status": "skipped", "reason": f"Tool {tool_name!r} is not configured for snapshots."}
    cwd = payload.get("cwd") or os.getcwd()
    project = find_project_root(cwd)
    store = default_snapshot_parent(project)
    report = create_cas_snapshot(project, store)
    return {
        "status": "saved",
        "tool_name": tool_name,
        "project": str(project),
        "snapshot_id": report["snapshot_id"],
        "store": report["store"],
        "file_count": report["file_count"],
        "unique_blob_bytes_written": report["unique_blob_bytes_written"],
    }


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        result = handle_event(payload)
    except Exception as exc:
        print(f"Reconstruct AI: pre-edit checkpoint failed; blocking tool call: {exc}", file=sys.stderr)
        return 2

    if result["status"] == "saved":
        print(
            "Reconstruct AI checkpoint saved before "
            f"{result['tool_name']}: {result['snapshot_id']} "
            f"({result['file_count']} files; "
            f"{result['unique_blob_bytes_written']} new blob bytes)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
