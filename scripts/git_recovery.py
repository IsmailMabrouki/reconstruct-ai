"""Read-only inventory and explicit export of unreachable Git blobs.

No refs, index entries, worktree files, or Git objects are modified. Export is
opt-in, writes one verified blob to a new file outside the repository, and
never overwrites an existing destination.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

OID_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")
DEFAULT_MAX_BYTES = 5 * 1024 * 1024
EXPORT_MAX_BYTES = 25 * 1024 * 1024


def _git(root: Path, args: list[str], *, timeout: int = 60, binary: bool = False, input_data: bytes | None = None):
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            input=input_data,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"Git command timed out after {timeout} seconds.") from exc
    if result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise ValueError(message or f"git exited with status {result.returncode}")
    return result.stdout if binary else result.stdout.decode("utf-8", "replace")


def repository_root(project: str | Path) -> Path:
    candidate = Path(project).expanduser().resolve()
    if not candidate.is_dir():
        raise ValueError(f"Project directory does not exist: {candidate}")
    root = Path(_git(candidate, ["rev-parse", "--show-toplevel"]).strip()).resolve()
    if not root.is_dir():
        raise ValueError("Git repository root is unavailable.")
    return root


def unreachable_objects(root: Path, max_bytes: int = DEFAULT_MAX_BYTES) -> list[dict]:
    """Return bounded metadata for unreachable objects and paths from commits."""
    if max_bytes < 1 or max_bytes > EXPORT_MAX_BYTES:
        raise ValueError(f"max_bytes must be between 1 and {EXPORT_MAX_BYTES}.")
    output = _git(root, ["fsck", "--full", "--no-reflogs", "--unreachable", "--no-progress"])
    found: dict[str, dict] = {}
    object_types: dict[str, str] = {}
    object_ids = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) != 3 or parts[0] not in {"unreachable", "dangling"}:
            continue
        kind, oid = parts[1], parts[2].lower()
        if kind in {"blob", "commit", "tree", "tag"} and OID_RE.fullmatch(oid):
            object_types[oid] = kind
            object_ids.append(oid)

    # Batch metadata lookup avoids spawning one Git process per object.
    sizes: dict[str, int] = {}
    if object_ids:
        checked = _git(
            root, ["cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)"],
            input_data=("\n".join(sorted(set(object_ids))) + "\n").encode("ascii"),
        )
        for line in checked.splitlines():
            fields = line.split()
            if len(fields) == 3 and fields[1] in {"blob", "commit", "tree", "tag"}:
                try:
                    sizes[fields[0].lower()] = int(fields[2])
                except ValueError:
                    continue
    for oid, kind in object_types.items():
        if oid in sizes:
            found[oid] = {"oid": oid, "type": kind, "size": sizes[oid], "paths": []}

    # Map paths only onto blobs fsck itself marked unreachable. A commit tree
    # can also contain blobs shared with reachable history; those are not
    # recovery candidates and must not be mislabeled as unreachable.
    for item in list(found.values()):
        if item["type"] != "commit":
            continue
        listing = _git(root, ["ls-tree", "-r", "-z", "--full-tree", item["oid"]], binary=True)
        for record in listing.split(b"\0"):
            if not record:
                continue
            metadata, separator, raw_path = record.partition(b"\t")
            fields = metadata.decode("ascii", "replace").split()
            if not separator or len(fields) != 3 or fields[1] != "blob":
                continue
            blob = found.get(fields[2].lower())
            if blob is None or blob["type"] != "blob":
                continue
            path = os.fsdecode(raw_path)
            if path not in blob["paths"]:
                blob["paths"].append(path)
            if item["oid"] not in blob.setdefault("commits", []):
                blob["commits"].append(item["oid"])

    candidates = []
    for item in found.values():
        if item["type"] != "blob" or item["size"] is None:
            continue
        item["paths"].sort()
        item["recoverable"] = item["size"] <= max_bytes
        item["reason"] = None if item["recoverable"] else f"object exceeds {max_bytes}-byte inventory limit"
        candidates.append(item)
    return sorted(candidates, key=lambda entry: (entry["paths"][0] if entry["paths"] else "", entry["oid"]))


def export_blob(project: str | Path, oid: str, output: str | Path) -> dict:
    """Export one exact Git blob to a new file outside the repository."""
    if not isinstance(oid, str) or not OID_RE.fullmatch(oid):
        raise ValueError("A valid full Git object ID is required.")
    root = repository_root(project)
    kind = _git(root, ["cat-file", "-t", oid.lower()]).strip()
    if kind != "blob":
        raise ValueError(f"Object {oid} is {kind}, not a blob; refusing export.")
    candidates = unreachable_objects(root, max_bytes=EXPORT_MAX_BYTES)
    if not any(item["oid"] == oid.lower() for item in candidates):
        raise ValueError("Object is not an identified unreachable Git blob; refusing export.")
    destination = Path(output).expanduser().absolute()
    resolved_parent = destination.parent.resolve()
    if resolved_parent == root or root in resolved_parent.parents:
        raise ValueError("Recovery export must be outside the Git repository.")
    destination = resolved_parent / destination.name
    if destination.exists() or destination.is_symlink():
        raise ValueError(f"Refusing to overwrite existing export path: {destination}")
    size = int(_git(root, ["cat-file", "-s", oid.lower()]).strip())
    if size > EXPORT_MAX_BYTES:
        raise ValueError(f"Blob is {size} bytes; export limit is {EXPORT_MAX_BYTES}.")
    content = _git(root, ["cat-file", "blob", oid.lower()], binary=True)
    if len(content) != size:
        raise ValueError("Git blob size did not match the extracted content.")
    resolved_parent.mkdir(parents=True, exist_ok=True)
    try:
        with destination.open("xb") as stream:
            stream.write(content)
    except FileExistsError:
        raise ValueError(f"Refusing to overwrite existing export path: {destination}") from None
    digest = hashlib.sha256(content).hexdigest()
    return {
        "mode": "EXACT_GIT_BLOB_EXPORT",
        "object_id": oid.lower(),
        "object_type": "blob",
        "size_bytes": size,
        "sha256": digest,
        "output": str(destination),
        "evidence": "Exact bytes returned by git cat-file; not reconstructed or inferred.",
        "safety": "Repository refs, objects, index, and working files were not modified.",
    }


def cmd_git_recover(args) -> None:
    root = repository_root(args.project)
    candidates = unreachable_objects(root, args.max_bytes)
    print(json.dumps({
        "mode": "READ_ONLY_UNREACHABLE_BLOB_INVENTORY",
        "repository": str(root),
        "candidate_count": len(candidates),
        "candidates": candidates[:1000],
        "truncated": len(candidates) > 1000,
        "note": "Paths are available when an unreachable commit contains the blob. A standalone dangling blob may have no recoverable filename.",
        "safety": "No Git refs, objects, index entries, or working files were modified.",
    }, indent=2))


def cmd_git_extract(args) -> None:
    print(json.dumps(export_blob(args.project, args.oid, args.output), indent=2))



def summarize_ref_candidates(project: str | Path, *, max_refs: int = 500, max_stashes: int = 200) -> dict:
    """Summarize branch, remote-tracking, tag, and stash candidates read-only.

    Remote URLs are deliberately not queried or returned because they may embed
    credentials. This is an inventory, not a trust ranking or a fetch operation.
    """
    if isinstance(max_refs, bool) or not isinstance(max_refs, int) or not 1 <= max_refs <= 5000:
        raise ValueError("max_refs must be between 1 and 5000.")
    if isinstance(max_stashes, bool) or not isinstance(max_stashes, int) or not 1 <= max_stashes <= 2000:
        raise ValueError("max_stashes must be between 1 and 2000.")
    root = repository_root(project)

    def read_refs(prefix: str) -> dict:
        fmt = "%(refname)%09%(objectname)%09%(objecttype)%09%(creatordate:iso-strict)%09%(subject)%09%(upstream)%09%(symref)"
        raw = _git(root, ["for-each-ref", f"--format={fmt}", prefix])
        rows = []
        for line in raw.splitlines():
            fields = line.split("\t", 6)
            if len(fields) != 7:
                continue
            refname, oid, object_type, created, subject, upstream, symref = fields
            rows.append({
                "ref": refname,
                "object_id": oid,
                "object_type": object_type,
                "created_at": created or None,
                "subject": subject.replace("\t", " ") or None,
                "upstream": upstream or None,
                "symbolic_target": symref or None,
            })
        rows.sort(key=lambda item: (item["created_at"] or "", item["ref"]), reverse=True)
        return {"items": rows[:max_refs], "count": len(rows), "truncated": len(rows) > max_refs}

    try:
        current = _git(root, ["symbolic-ref", "--quiet", "--short", "HEAD"]).strip()
    except ValueError:  # Detached HEAD is a valid repository state.
        current = ""
    branches = read_refs("refs/heads/")
    remote_branches = read_refs("refs/remotes/")
    tags = read_refs("refs/tags/")
    stash_ids = _git(root, ["stash", "list", "--format=%H"]).splitlines()
    stashes = []
    for index, oid in enumerate(stash_ids[:max_stashes]):
        metadata = _git(root, [
            "show", "-s", "--date=iso-strict",
            "--format=%H%x09%ad%x09%s", oid,
        ]).strip()
        fields = metadata.split("\t", 2)
        if len(fields) != 3:
            continue
        object_id, created, subject = fields
        stashes.append({
            "object_id": object_id,
            "selector": f"stash@{{{index}}}",
            "created_at": created or None,
            "subject": subject or None,
        })
    return {
        "current_branch": current or None,
        "local_branches": branches,
        "remote_tracking_branches": remote_branches,
        "tags": tags,
        "stashes": {
            "items": stashes[:max_stashes],
            "count": len(stash_ids),
            "truncated": len(stash_ids) > max_stashes,
        },
        "interpretation": (
            "Inventory only. Ref presence and recency do not prove that a candidate "
            "contains the intended or trustworthy implementation. Remote URLs are omitted; "
            "remote-tracking refs are local records and are not fetched or refreshed."
        ),
    }
