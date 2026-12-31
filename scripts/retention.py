"""Conservative retention and garbage collection for CAS snapshot stores."""
from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import re

FORMAT = "reconstruct-ai-cas-v1"
_HEX = re.compile(r"^[0-9a-f]{64}$")


@contextmanager
def store_lock(store):
    """Serialize snapshot publication and GC; never break an existing lock."""
    store = Path(store).expanduser().resolve()
    store.mkdir(parents=True, exist_ok=True)
    lock = store / ".store.lock"
    if lock.is_symlink():
        raise ValueError("Snapshot store lock path is a symlink; refusing.")
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise RuntimeError(
            f"Snapshot store is locked ({lock}). Ensure no snapshot or GC process "
            "is active; remove the lock directory only after verifying its owner is gone."
        ) from exc
    try:
        owner = lock / "owner.json"
        owner.write_text(json.dumps({
            "pid": os.getpid(),
            "created_at": datetime.now().astimezone().isoformat(),
        }, indent=2) + "\n", encoding="utf-8")
        yield
    finally:
        if owner.exists() and not owner.is_symlink():
            owner.unlink()
        lock.rmdir()


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_child(root, *parts):
    cursor = root
    for part in parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(f"Snapshot store contains a symlink component: {cursor}")
    return cursor


def _read_manifests(store):
    folder = _safe_child(store, "manifests")
    if not folder.exists():
        return []
    if not folder.is_dir():
        raise ValueError("Snapshot manifests path is not a directory.")
    result = []
    for path in sorted(folder.iterdir()):
        if path.is_symlink():
            raise ValueError(f"Symlink found in manifest directory: {path}")
        if not path.is_file() or not path.name.endswith(".json"):
            raise ValueError(f"Unexpected entry in manifest directory: {path.name}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Cannot safely parse manifest {path.name}: {exc}") from exc
        snapshot_id = data.get("snapshot_id") if isinstance(data, dict) else None
        if (data.get("format") != FORMAT or not isinstance(snapshot_id, str)
                or not snapshot_id.startswith("snapshot-")
                or path.name != snapshot_id + ".json"
                or not isinstance(data.get("files"), dict)):
            raise ValueError(f"Unsupported or invalid snapshot manifest: {path.name}")
        created = data.get("created_at")
        try:
            created_at = datetime.fromisoformat(created)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid created_at in manifest {path.name}") from exc
        result.append((created_at, path, data))
    return result


def plan_gc(store, keep_last=20):
    """Plan pruning while validating every manifest and every referenced blob."""
    if isinstance(keep_last, bool) or not isinstance(keep_last, int) or keep_last < 1:
        raise ValueError("keep_last must be an integer of at least 1.")
    store = Path(store).expanduser().resolve()
    with store_lock(store):
        manifests = _read_manifests(store)
        ordered = sorted(manifests, key=lambda row: (row[0], row[1].name), reverse=True)
        kept = ordered[:keep_last]
        pruned = ordered[keep_last:]
        retained_hashes = set()
        all_hashes = set()
        for _, path, data in manifests:
            for name, item in data["files"].items():
                if (not isinstance(name, str) or not name or name.startswith("/")
                        or "\\" in name or any(p in ("", ".", "..") for p in name.split("/"))):
                    raise ValueError(f"Unsafe path in manifest {path.name}: {name!r}")
                if not isinstance(item, dict):
                    raise ValueError(f"Invalid file entry in manifest {path.name}: {name}")
                digest = item.get("sha256")
                if not isinstance(digest, str) or not _HEX.fullmatch(digest):
                    raise ValueError(f"Invalid content hash in manifest {path.name}: {name}")
                blob = _safe_child(store, "blobs", "sha256", digest[:2], digest)
                if blob.is_symlink() or not blob.is_file() or _hash(blob) != digest:
                    raise ValueError(f"Referenced blob is missing or corrupt: {digest}")
                all_hashes.add(digest)
                if (path, data) in [(k[1], k[2]) for k in kept]:
                    retained_hashes.add(digest)
        blob_root = _safe_child(store, "blobs", "sha256")
        orphaned = []
        if blob_root.exists():
            if not blob_root.is_dir():
                raise ValueError("Blob root is not a directory.")
            for prefix in sorted(blob_root.iterdir()):
                if prefix.is_symlink() or not prefix.is_dir() or not re.fullmatch(r"[0-9a-f]{2}", prefix.name):
                    raise ValueError(f"Unexpected or unsafe blob directory: {prefix}")
                for blob in sorted(prefix.iterdir()):
                    if blob.is_symlink() or not blob.is_file() or not _HEX.fullmatch(blob.name):
                        raise ValueError(f"Unexpected or unsafe blob entry: {blob}")
                    if blob.name[:2] != prefix.name:
                        raise ValueError(f"Blob stored under the wrong prefix: {blob}")
                    if blob.name not in retained_hashes:
                        orphaned.append(blob)
        prune_manifest_paths = [path for _, path, _ in pruned]
        bytes_to_free = sum(p.stat().st_size for p in orphaned) + sum(p.stat().st_size for p in prune_manifest_paths)
        return {
            "store": str(store),
            "keep_last": keep_last,
            "snapshot_count": len(manifests),
            "retained_snapshot_ids": [data["snapshot_id"] for _, _, data in kept],
            "pruned_snapshot_ids": [data["snapshot_id"] for _, _, data in pruned],
            "orphan_blob_count": len(orphaned),
            "orphan_blob_bytes": sum(p.stat().st_size for p in orphaned),
            "manifest_bytes_removed": sum(p.stat().st_size for p in prune_manifest_paths),
            "estimated_bytes_reclaimed": bytes_to_free,
            "manifest_paths": [str(p) for p in prune_manifest_paths],
            "blob_paths": [str(p) for p in orphaned],
        }


def garbage_collect(store, keep_last=20, apply=False):
    """Preview by default; delete old manifests before unreferenced blobs."""
    store = Path(store).expanduser().resolve()
    with store_lock(store):
        plan = plan_gc_unlocked(store, keep_last)
        if not apply:
            return {"mode": "DRY_RUN_GC", **plan,
                    "instruction": "Review the full prune list; pass --apply only after approval."}
        # Re-plan while holding the same lock immediately before deletion.
        for name in plan["manifest_paths"]:
            Path(name).unlink()
        for name in plan["blob_paths"]:
            Path(name).unlink()
        return {"mode": "APPLIED_GC", **plan}


def plan_gc_unlocked(store, keep_last):
    """Internal planner for callers already holding store_lock."""
    manifests = _read_manifests(store)
    ordered = sorted(manifests, key=lambda row: (row[0], row[1].name), reverse=True)
    kept, pruned = ordered[:keep_last], ordered[keep_last:]
    retained_hashes = set()
    for _, path, data in manifests:
        for name, item in data["files"].items():
            if (not isinstance(name, str) or not name or name.startswith("/")
                    or "\\" in name or any(p in ("", ".", "..") for p in name.split("/"))):
                raise ValueError(f"Unsafe path in manifest {path.name}: {name!r}")
            if not isinstance(item, dict):
                raise ValueError(f"Invalid file entry in manifest {path.name}: {name}")
            digest = item.get("sha256")
            if not isinstance(digest, str) or not _HEX.fullmatch(digest):
                raise ValueError(f"Invalid content hash in manifest {path.name}: {name}")
            blob = _safe_child(store, "blobs", "sha256", digest[:2], digest)
            if blob.is_symlink() or not blob.is_file() or _hash(blob) != digest:
                raise ValueError(f"Referenced blob is missing or corrupt: {digest}")
            if any(path == kept_path for _, kept_path, _ in kept):
                retained_hashes.add(digest)
    orphaned = []
    blob_root = _safe_child(store, "blobs", "sha256")
    if blob_root.exists():
        if not blob_root.is_dir():
            raise ValueError("Blob root is not a directory.")
        for prefix in sorted(blob_root.iterdir()):
            if prefix.is_symlink() or not prefix.is_dir() or not re.fullmatch(r"[0-9a-f]{2}", prefix.name):
                raise ValueError(f"Unexpected or unsafe blob directory: {prefix}")
            for blob in sorted(prefix.iterdir()):
                if blob.is_symlink() or not blob.is_file() or not _HEX.fullmatch(blob.name):
                    raise ValueError(f"Unexpected or unsafe blob entry: {blob}")
                if blob.name[:2] != prefix.name:
                    raise ValueError(f"Blob stored under the wrong prefix: {blob}")
                if blob.name not in retained_hashes:
                    orphaned.append(blob)
    manifest_paths = [path for _, path, _ in pruned]
    return {
        "store": str(store), "keep_last": keep_last, "snapshot_count": len(manifests),
        "retained_snapshot_ids": [data["snapshot_id"] for _, _, data in kept],
        "pruned_snapshot_ids": [data["snapshot_id"] for _, _, data in pruned],
        "orphan_blob_count": len(orphaned),
        "orphan_blob_bytes": sum(p.stat().st_size for p in orphaned),
        "manifest_bytes_removed": sum(p.stat().st_size for p in manifest_paths),
        "estimated_bytes_reclaimed": sum(p.stat().st_size for p in orphaned + manifest_paths),
        "manifest_paths": [str(p) for p in manifest_paths],
        "blob_paths": [str(p) for p in orphaned],
    }
