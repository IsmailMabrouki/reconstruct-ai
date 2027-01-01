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


def _candidate_blob(root: Path, commit: str, relative: str):
    """Return safe tree metadata for one literal path, without reading blob contents."""
    raw = _run(root, ["--literal-pathspecs", "ls-tree", "-z", commit, "--", relative], binary=True)
    records = [record for record in raw.split(b"\x00") if record]
    if not records:
        return None
    if len(records) != 1:
        raise ValueError("Git returned multiple tree entries for the requested path.")
    metadata, separator, raw_path = records[0].partition(b"\t")
    fields = metadata.decode("ascii", "replace").split()
    if not separator or os.fsdecode(raw_path) != relative or len(fields) != 3:
        raise ValueError("Git returned an unexpected tree entry for the requested path.")
    mode, kind, oid = fields
    if kind != "blob":
        return {"available": False, "reason": "Path is not a regular file blob.", "object_id": oid}
    if mode == "120000":
        return {"available": False, "reason": "Candidate path is a symlink; content comparison is refused.", "object_id": oid}
    size_text = _run(root, ["cat-file", "-s", oid]).strip()
    if not size_text.isdigit():
        raise ValueError("Git returned an invalid candidate blob size.")
    return {"available": True, "object_id": oid, "size_bytes": int(size_text)}


def _path_provenance(root: Path, commit: str, relative: str):
    raw = _run(root, [
        "--literal-pathspecs", "log", "-1",
        "--format=%H%x09%an%x09%aI%x09%s", commit, "--", relative,
    ]).strip()
    fields = raw.split("\t", 3)
    if len(fields) != 4:
        return None
    return {
        "last_change_commit": fields[0],
        "author": fields[1],
        "authored_at": fields[2],
        "subject": fields[3],
    }


def assess_git_candidates(
    project: str | Path,
    file_path: str,
    incident_ref: str,
    *,
    known_good_ref: str | None = None,
    max_candidates: int = 200,
) -> dict:
    """Create an explainable, path-specific Git candidate triage list.

    The ordering is a review-priority heuristic, never a correctness or trust score.
    No refs, index, worktree, or remote state are modified.
    """
    try:
        from reconstruct import safe_rel
    except ModuleNotFoundError:
        from scripts.reconstruct import safe_rel
    try:
        from git_recovery import summarize_ref_candidates
    except ModuleNotFoundError:
        from scripts.git_recovery import summarize_ref_candidates

    if isinstance(max_candidates, bool) or not isinstance(max_candidates, int) or not 1 <= max_candidates <= 1000:
        raise ValueError("max_candidates must be between 1 and 1000.")
    relative = safe_rel(file_path).as_posix()
    root = Path(_run(Path(project).expanduser().resolve(), ["rev-parse", "--show-toplevel"]).strip()).resolve()
    incident = _commit(root, incident_ref)
    known_good = _commit(root, known_good_ref) if known_good_ref else None
    incident_entry = _candidate_blob(root, incident, relative)
    known_good_entry = _candidate_blob(root, known_good, relative) if known_good else None
    if known_good and not known_good_entry:
        raise ValueError("The requested file does not exist in the supplied known-good ref.")
    if known_good_entry and not known_good_entry.get("available"):
        raise ValueError("The supplied known-good ref does not contain a regular file at this path.")

    inventory = summarize_ref_candidates(root)
    sources = []
    for source_type, key in (
        ("local_branch", "local_branches"),
        ("remote_tracking_branch", "remote_tracking_branches"),
        ("tag", "tags"),
    ):
        for item in inventory[key]["items"]:
            sources.append({
                "source_type": source_type,
                "ref": item["ref"],
                "created_at": item.get("created_at"),
                "subject": item.get("subject"),
            })
    for item in inventory["stashes"]["items"]:
        sources.append({
            "source_type": "stash",
            "ref": item["selector"],
            "created_at": item.get("created_at"),
            "subject": item.get("subject"),
        })
    if inventory.get("current_branch") is None:
        sources.append({"source_type": "detached_head", "ref": "HEAD", "created_at": None, "subject": None})

    candidates = []
    seen = set()
    selected_sources = sources[:max_candidates]
    for source in selected_sources:
        try:
            commit = _commit(root, source["ref"])
        except ValueError as exc:
            candidates.append({
                **source,
                "commit": None,
                "path_available": False,
                "blob_object_id": None,
                "size_bytes": None,
                "matches_known_good_blob": False,
                "differs_from_incident_blob": False,
                "path_provenance": None,
                "review_group": 4,
                "review_reason": f"Candidate does not resolve to a commit: {exc}",
            })
            continue
        identity = (source["source_type"], commit)
        if identity in seen:
            continue
        seen.add(identity)
        entry = _candidate_blob(root, commit, relative)
        available = bool(entry and entry.get("available"))
        blob_id = entry.get("object_id") if entry else None
        matches_known_good = bool(known_good_entry and available and blob_id == known_good_entry["object_id"])
        differs_from_incident = bool(available and (
            not incident_entry or not incident_entry.get("available")
            or blob_id != incident_entry["object_id"]
        ))
        if matches_known_good:
            group, rationale = 1, "Exact Git blob match to the user-supplied known-good ref."
        elif available and differs_from_incident:
            group, rationale = 2, "Contains different file content from the incident ref; inspect the diff and behavior."
        elif available:
            group, rationale = 3, "Contains the same file blob as the incident ref; unlikely to recover this file's regression."
        else:
            group, rationale = 4, (entry or {}).get("reason", "The path is absent from this candidate.")
        candidates.append({
            **source,
            "commit": commit,
            "path_available": available,
            "blob_object_id": blob_id,
            "size_bytes": entry.get("size_bytes") if available else None,
            "matches_known_good_blob": matches_known_good,
            "differs_from_incident_blob": differs_from_incident,
            "path_provenance": _path_provenance(root, commit, relative) if available else None,
            "review_group": group,
            "review_reason": rationale,
        })

    candidates.sort(key=lambda item: (
        item["review_group"],
        item["source_type"],
        item["ref"],
        item["commit"],
    ))
    for index, candidate in enumerate(candidates, 1):
        candidate["review_order"] = index

    return {
        "mode": "READ_ONLY_GIT_CANDIDATE_TRIAGE",
        "repository": str(root),
        "path": relative,
        "incident": {
            "ref": incident_ref,
            "commit": incident,
            "blob_object_id": incident_entry.get("object_id") if incident_entry else None,
            "path_available": bool(incident_entry and incident_entry.get("available")),
        },
        "known_good": ({
            "ref": known_good_ref,
            "commit": known_good,
            "blob_object_id": known_good_entry["object_id"],
        } if known_good_entry else None),
        "candidate_count": len(candidates),
        "ranked_candidates": candidates,
        "inventory_truncated": any(
            inventory[key]["truncated"] for key in ("local_branches", "remote_tracking_branches", "tags")
        ) or inventory["stashes"]["truncated"] or len(sources) > max_candidates,
        "ordering_policy": (
            "Review grouping only: exact blob matches to an explicitly supplied known-good ref first, "
            "then files differing from the incident blob, then identical blobs, then missing/unsupported paths. "
            "This is not a trust, correctness, or safety score. Ref presence, timestamps, branch type, and "
            "blob identity do not prove intended behavior."
        ),
        "safety": "Read-only Git queries only; no fetch, checkout, ref/index/worktree write, or file-content export.",
    }



def plan_git_bisect(
    project: str | Path,
    known_good_ref: str,
    known_bad_ref: str,
    *,
    max_commits: int = 100000,
) -> dict:
    """Plan a Git bisect without checking out commits or executing project code.

    The known-good commit must be an ancestor of the known-bad commit. The
    estimate assumes each test result cleanly divides the remaining candidates;
    merges and skipped/ambiguous commits can require additional investigation.
    """
    if isinstance(max_commits, bool) or not isinstance(max_commits, int) or not 1 <= max_commits <= 1_000_000:
        raise ValueError("max_commits must be between 1 and 1000000.")
    root = Path(_run(Path(project).expanduser().resolve(), ["rev-parse", "--show-toplevel"]).strip()).resolve()
    good = _commit(root, known_good_ref)
    bad = _commit(root, known_bad_ref)
    try:
        merge_base = _run(root, ["merge-base", good, bad]).strip().lower()
    except ValueError as exc:
        raise ValueError("Known-good and known-bad refs must share history.") from exc
    if merge_base != good:
        raise ValueError("Known-good ref must be an ancestor of known-bad ref; verify the regression boundary.")
    count_text = _run(root, ["rev-list", "--count", f"{good}..{bad}"]).strip()
    if not count_text.isdigit():
        raise ValueError("Git returned an invalid commit count for the bisect range.")
    commit_count = int(count_text)
    if commit_count < 1:
        raise ValueError("Known-good and known-bad refs do not define a non-empty bisect range.")
    if commit_count > max_commits:
        raise ValueError(f"Bisect range contains {commit_count} commits, exceeding max_commits={max_commits}.")
    import math
    estimated_checks = math.ceil(math.log2(commit_count + 1))
    return {
        "mode": "READ_ONLY_GIT_BISECT_PLAN",
        "repository": str(root),
        "known_good": {"ref": known_good_ref, "commit": good},
        "known_bad": {"ref": known_bad_ref, "commit": bad},
        "range": {
            "commit_count": commit_count,
            "max_commits": max_commits,
            "estimated_checks": estimated_checks,
            "estimate_note": "Approximate binary-search test count; merge topology, skipped commits, flaky tests, and ambiguous outcomes can increase it.",
        },
        "execution": {
            "started": False,
            "checkout_performed": False,
            "tests_executed": False,
            "next_step": "Review the boundary and choose a deterministic, side-effect-safe test before any isolated execution is designed or approved.",
        },
        "safety": "Read-only Git queries only. No checkout, bisect state, refs, index, working tree, or project files were modified; no project command was executed.",
        "interpretation": "Git bisect can identify an introducing commit only when the supplied good/bad endpoints are accurate and the test gives reliable good/bad results. This plan does not prove causation.",
    }
