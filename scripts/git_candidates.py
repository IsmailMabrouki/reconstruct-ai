"""Bounded, read-only comparison and content preview for Git recovery candidates."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

OID_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
MAX_FILES = 1000
DEFAULT_PREVIEW_BYTES = 64 * 1024
MAX_PREVIEW_BYTES = 1024 * 1024


def _run(root: Path, args: list[str], *, binary: bool = False, timeout: int = 30):
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Git query failed: {exc}") from exc
    if result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise ValueError(message or f"Git exited with status {result.returncode}")
    return result.stdout if binary else result.stdout.decode("utf-8", "replace")


def _commit(root: Path, ref: str) -> str:
    if not isinstance(ref, str) or not ref or ref.startswith("-") or "\x00" in ref:
        raise ValueError("A non-empty Git commit or ref name is required.")
    oid = _run(root, ["rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"]).strip().lower()
    if not OID_RE.fullmatch(oid):
        raise ValueError("Git did not resolve the candidate to a full commit ID.")
    return oid


def compare_candidates(project: str | Path, base_ref: str, candidate_ref: str, *, max_files: int = 200) -> dict:
    """Compare two commit trees and report ancestry and bounded changed-path metadata."""
    if isinstance(max_files, bool) or not isinstance(max_files, int) or not 1 <= max_files <= MAX_FILES:
        raise ValueError(f"max_files must be between 1 and {MAX_FILES}.")
    root = Path(_run(Path(project).expanduser().resolve(), ["rev-parse", "--show-toplevel"]).strip()).resolve()
    base = _commit(root, base_ref)
    candidate = _commit(root, candidate_ref)
    counts = _run(root, ["rev-list", "--left-right", "--count", f"{base}...{candidate}"]).strip().split()
    if len(counts) != 2 or not all(value.isdigit() for value in counts):
        raise ValueError("Git returned invalid ancestry counts.")
    merge_base, merge_error = None, None
    try:
        merge_base = _run(root, ["merge-base", base, candidate]).strip()
    except ValueError as exc:
        merge_error = str(exc)
    raw = _run(root, ["diff", "--no-ext-diff", "--no-renames", "--name-status", "-z", base, candidate], binary=True)
    fields = raw.decode("utf-8", "surrogateescape").split("\x00")
    changes = []
    index = 0
    while index + 1 < len(fields):
        status, path = fields[index], fields[index + 1]
        index += 2
        if status and path:
            changes.append({"status": status, "path": path})
    return {
        "mode": "READ_ONLY_GIT_CANDIDATE_COMPARISON",
        "repository": str(root),
        "base": {"ref": base_ref, "commit": base},
        "candidate": {"ref": candidate_ref, "commit": candidate},
        "ancestry": {
            "base_only_commits": int(counts[0]),
            "candidate_only_commits": int(counts[1]),
            "merge_base": merge_base,
            "unrelated_histories": merge_base is None,
            "merge_base_error": merge_error,
        },
        "changed_paths": changes[:max_files],
        "changed_path_count": len(changes),
        "truncated": len(changes) > max_files,
        "interpretation": "Tree differences and ancestry are evidence, not a trust ranking. Review incident timing, tests, dependencies, and behavior before selecting a candidate.",
        "safety": "No checkout, fetch, ref update, index update, or working-tree write was performed.",
    }


def preview_candidate_file(project: str | Path, candidate_ref: str, file_path: str, *, max_bytes: int = DEFAULT_PREVIEW_BYTES) -> dict:
    """Preview one bounded UTF-8 text blob from a candidate commit without writing it."""
    try:
        from reconstruct import safe_rel
    except ModuleNotFoundError:
        from scripts.reconstruct import safe_rel

    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not 1 <= max_bytes <= MAX_PREVIEW_BYTES:
        raise ValueError(f"max_bytes must be between 1 and {MAX_PREVIEW_BYTES}.")
    relative = safe_rel(file_path).as_posix()
    root = Path(_run(Path(project).expanduser().resolve(), ["rev-parse", "--show-toplevel"]).strip()).resolve()
    commit = _commit(root, candidate_ref)
    tree = _run(root, ["ls-tree", "-z", commit, "--", relative], binary=True)
    records = [record for record in tree.split(b"\x00") if record]
    if len(records) != 1:
        raise ValueError("The requested path does not resolve to exactly one file in the candidate commit.")
    metadata, separator, raw_path = records[0].partition(b"\t")
    parts = metadata.decode("ascii", "replace").split()
    if not separator or os.fsdecode(raw_path) != relative or len(parts) != 3:
        raise ValueError("Git returned an unexpected tree entry for the requested path.")
    mode, kind, oid = parts
    if kind != "blob" or mode == "120000":
        raise ValueError("Only regular file blobs can be previewed; symlinks and non-file entries are refused.")
    size_text = _run(root, ["cat-file", "-s", oid]).strip()
    if not size_text.isdigit():
        raise ValueError("Git returned an invalid blob size.")
    size = int(size_text)
    if size > max_bytes:
        return {
            "mode": "READ_ONLY_GIT_FILE_PREVIEW",
            "candidate_commit": commit,
            "path": relative,
            "object_id": oid,
            "size_bytes": size,
            "previewed": False,
            "reason": f"File exceeds the {max_bytes}-byte preview limit.",
            "safety": "No file content was written.",
        }
    data = _run(root, ["cat-file", "blob", oid], binary=True)
    if len(data) != size:
        raise ValueError("Git blob size did not match the extracted content.")
    if b"\x00" in data:
        return {
            "mode": "READ_ONLY_GIT_FILE_PREVIEW",
            "candidate_commit": commit,
            "path": relative,
            "object_id": oid,
            "size_bytes": size,
            "previewed": False,
            "reason": "Binary content detected; raw bytes are not printed.",
            "safety": "No file content was written.",
        }
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "mode": "READ_ONLY_GIT_FILE_PREVIEW",
            "candidate_commit": commit,
            "path": relative,
            "object_id": oid,
            "size_bytes": size,
            "previewed": False,
            "reason": "Content is not valid UTF-8 text; raw bytes are not printed.",
            "safety": "No file content was written.",
        }
    provenance = _run(root, [
        "log", "-1", "--format=%H%x09%an%x09%aI%x09%s", commit, "--", relative,
    ]).strip()
    fields = provenance.split("\t", 3)
    return {
        "mode": "READ_ONLY_GIT_FILE_PREVIEW",
        "candidate_commit": commit,
        "path": relative,
        "object_id": oid,
        "size_bytes": size,
        "sha256": hashlib.sha256(data).hexdigest(),
        "previewed": True,
        "content": content,
        "path_provenance": ({
            "last_change_commit": fields[0],
            "author": fields[1],
            "authored_at": fields[2],
            "subject": fields[3],
        } if len(fields) == 4 else None),
        "interpretation": "This is exact content stored in the selected Git commit. It is not proof that the implementation is correct or safe.",
        "safety": "Read-only preview; no checkout or working-tree write was performed.",
    }
