"""Content-addressed snapshots and rollback-capable multi-file restore."""
from __future__ import annotations
import hashlib, json, os, shutil, stat, tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath

FORMAT = "reconstruct-ai-cas-v1"

def safe_relative(value):
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("A non-empty project-relative path is required.")
    normalized = value.replace("\\", "/")
    win = PureWindowsPath(value)
    parts = normalized.split("/")
    if normalized.startswith("/") or win.drive or win.root or any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"Unsafe project-relative path: {value!r}")
    return PurePosixPath(*parts)

def _target(root, relative):
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(f"Symlink path component is not supported: {cursor}")
    resolved = cursor.resolve(strict=False)
    if resolved != root and root not in resolved.parents:
        raise ValueError(f"Path escapes project root: {relative}")
    return cursor

def _store_path(store, *parts):
    cursor = store
    for part in parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(f"Snapshot store contains a symlink component: {cursor}")
    return cursor


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

def _put_blob(store, source, digest):
    blob = _store_path(store, "blobs", "sha256", digest[:2], digest)
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob = _store_path(store, "blobs", "sha256", digest[:2], digest)
    if blob.exists():
        if not blob.is_file() or _hash(blob) != digest:
            raise ValueError(f"Existing content-addressed blob is corrupt: {blob}")
        return 0
    fd, temp_name = tempfile.mkstemp(prefix=".blob-", dir=str(blob.parent))
    temp = Path(temp_name)
    hasher = hashlib.sha256()
    try:
        with os.fdopen(fd, "wb") as output, source.open("rb") as input_stream:
            before = source.stat()
            for chunk in iter(lambda: input_stream.read(1024 * 1024), b""):
                hasher.update(chunk); output.write(chunk)
            output.flush(); os.fsync(output.fileno())
            after = source.stat()
        if hasher.hexdigest() != digest or before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
            raise ValueError(f"Source changed while snapshotting: {source}")
        try:
            os.link(temp, blob)
        except FileExistsError:
            if _hash(blob) != digest:
                raise ValueError(f"Concurrent blob publication produced invalid data: {blob}")
        return blob.stat().st_size
    finally:
        temp.unlink(missing_ok=True)

def create_snapshot(project, store, files=None):
    project, store = Path(project).expanduser().resolve(), Path(store).expanduser().resolve()
    if not project.is_dir(): raise ValueError(f"Project directory does not exist: {project}")
    if store == project or project in store.parents: raise ValueError("Snapshot store must be outside the project directory.")
    selected = None if files is None else {safe_relative(x).as_posix() for x in files}
    entries, written = {}, 0
    for current, dirs, names in os.walk(project, topdown=True, followlinks=False):
        base = Path(current)
        dirs[:] = sorted(d for d in dirs if d not in {".git", ".reconstruct", "__pycache__", "node_modules", ".venv", "venv", "build", "dist"} and not (base / d).is_symlink())
        for name in sorted(names):
            source = base / name
            relative = source.relative_to(project).as_posix()
            if source.is_symlink() or not source.is_file() or name in {".DS_Store", "Thumbs.db"}: continue
            if source.suffix.lower() in {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}: continue
            if name.lower().startswith(".env") and name.lower() not in {".env.example", ".env.template"}: continue
            if selected is not None and relative not in selected: continue
            digest = _hash(source)
            written += _put_blob(store, source, digest)
            entries[relative] = {"sha256": digest, "mode": stat.S_IMODE(source.stat().st_mode), "size": source.stat().st_size}
    snapshot_id = "snapshot-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    manifest = {"format": FORMAT, "snapshot_id": snapshot_id, "created_at": datetime.now(timezone.utc).isoformat(), "project_root": str(project), "files": entries}
    folder = _store_path(store, "manifests"); folder.mkdir(parents=True, exist_ok=True)
    folder = _store_path(store, "manifests")
    destination = _store_path(store, "manifests", snapshot_id + ".json")
    fd, temp_name = tempfile.mkstemp(prefix=".manifest-", dir=str(folder))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(manifest, stream, indent=2); stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
        os.replace(temp, destination)
    finally: temp.unlink(missing_ok=True)
    return {"snapshot_id": snapshot_id, "manifest": str(destination), "store": str(store), "file_count": len(entries), "unique_blob_bytes_written": written}

def load_snapshot(store, snapshot_id):
    store = Path(store).expanduser().resolve()
    if not isinstance(snapshot_id, str) or not snapshot_id.startswith("snapshot-") or "/" in snapshot_id or "\\" in snapshot_id:
        raise ValueError("Invalid snapshot identifier.")
    path = _store_path(store, "manifests", snapshot_id + ".json")
    if path.is_symlink() or not path.is_file(): raise ValueError(f"Snapshot manifest not found: {snapshot_id}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != FORMAT or data.get("snapshot_id") != snapshot_id or not isinstance(data.get("files"), dict):
        raise ValueError("Unsupported or invalid snapshot manifest.")
    for name, item in data["files"].items():
        safe_relative(name)
        if not isinstance(item, dict): raise ValueError(f"Invalid manifest entry: {name}")
        digest, mode = item.get("sha256"), item.get("mode")
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest): raise ValueError(f"Invalid content hash: {name}")
        if not isinstance(mode, int) or mode < 0 or mode > 0o7777: raise ValueError(f"Invalid file mode: {name}")
    return data

def plan_restore(project, store, snapshot_id, files=None):
    project, store = Path(project).expanduser().resolve(), Path(store).expanduser().resolve()
    if not project.is_dir(): raise ValueError("Project directory does not exist.")
    if store == project or project in store.parents: raise ValueError("Snapshot store must be outside the project directory.")
    manifest = load_snapshot(store, snapshot_id)
    selected = sorted(manifest["files"]) if files is None else sorted({safe_relative(x).as_posix() for x in files})
    if not selected: raise ValueError("No files selected for restore.")
    plan = []
    for name in selected:
        if name not in manifest["files"]: raise ValueError(f"File is not present in snapshot: {name}")
        destination = _target(project, safe_relative(name))
        item = manifest["files"][name]
        blob = _store_path(store, "blobs", "sha256", item["sha256"][:2], item["sha256"])
        if blob.is_symlink() or not blob.is_file() or _hash(blob) != item["sha256"]: raise ValueError(f"Snapshot blob is missing or corrupt: {name}")
        exists = destination.exists()
        if exists and not destination.is_file(): raise ValueError(f"Destination is not a regular file: {name}")
        current = _hash(destination) if exists else None
        plan.append({"path": name, "exists": exists, "changed": current != item["sha256"], "current_sha256": current, "restore_sha256": item["sha256"], "size": item["size"]})
    return {"snapshot_id": snapshot_id, "project": str(project), "files": plan, "changed_count": sum(1 for x in plan if x["changed"])}

def restore_snapshot(project, store, snapshot_id, files=None, apply=False):
    plan = plan_restore(project, store, snapshot_id, files)
    if not apply: return {"mode": "DRY_RUN", **plan, "instruction": "Review every target. Apply only after explicit approval."}
    project, store = Path(project).expanduser().resolve(), Path(store).expanduser().resolve()
    manifest = load_snapshot(store, snapshot_id)
    tx = _store_path(store, "transactions", "restore-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    tx.mkdir(parents=True, exist_ok=False)
    tx = _store_path(store, "transactions", tx.name)
    staged, backups, applied = [], {}, []
    try:
        for item in plan["files"]:
            if not item["changed"]: continue
            dest = _target(project, safe_relative(item["path"])); dest.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=f".{dest.name}.reconstruct-", dir=str(dest.parent)); temp = Path(temp_name)
            entry = manifest["files"][item["path"]]
            blob = _store_path(store, "blobs", "sha256", entry["sha256"][:2], entry["sha256"])
            try:
                with os.fdopen(fd, "wb") as output, blob.open("rb") as source:
                    shutil.copyfileobj(source, output, 1024 * 1024); output.flush(); os.fsync(output.fileno())
                if _hash(temp) != entry["sha256"]: raise ValueError(f"Staged file failed hash verification: {item['path']}")
                os.chmod(temp, entry["mode"])
            except Exception:
                temp.unlink(missing_ok=True); raise
            staged.append((item["path"], dest, temp, item["exists"], item["current_sha256"]))
        for name, dest, _, expected_exists, expected_hash in staged:
            if dest.exists() != expected_exists or (expected_exists and (not dest.is_file() or _hash(dest) != expected_hash)):
                raise RuntimeError(f"Destination changed after restore preview: {name}")
            if expected_exists:
                backup = tx / "backup" / Path(*safe_relative(name).parts); backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, backup)
                if _hash(backup) != expected_hash:
                    raise RuntimeError(f"Destination changed while its backup was being created: {name}")
                backups[name] = backup
        journal = {"snapshot_id": snapshot_id, "targets": [x[0] for x in staged], "backups": {k: str(v) for k, v in backups.items()}, "state": "applying"}
        (tx / "journal.json").write_text(json.dumps(journal, indent=2) + "\n", encoding="utf-8")
        for name, dest, temp, expected_exists, expected_hash in staged:
            _target(project, safe_relative(name))
            if dest.exists() != expected_exists or (expected_exists and (not dest.is_file() or _hash(dest) != expected_hash)):
                raise RuntimeError(f"Destination changed immediately before replacement: {name}")
            os.replace(temp, dest); applied.append((name, dest))
        journal["state"] = "committed"
        (tx / "journal.json").write_text(json.dumps(journal, indent=2) + "\n", encoding="utf-8")
    except Exception as exc:
        errors = []
        for name, dest in reversed(applied):
            try:
                backup = backups.get(name)
                if backup is None: dest.unlink(missing_ok=True)
                else:
                    fd, temp_name = tempfile.mkstemp(prefix=f".{dest.name}.rollback-", dir=str(dest.parent)); os.close(fd)
                    temp = Path(temp_name)
                    try: shutil.copy2(backup, temp); os.replace(temp, dest)
                    finally: temp.unlink(missing_ok=True)
            except Exception as rollback_exc: errors.append(f"{name}: {rollback_exc}")
        for _, _, temp, _, _ in staged: temp.unlink(missing_ok=True)
        (tx / "journal.json").write_text(json.dumps({"state": "rolled_back" if not errors else "rollback_incomplete", "error": str(exc), "rollback_errors": errors}, indent=2) + "\n", encoding="utf-8")
        raise RuntimeError(f"Restore failed: {exc}; rollback errors: {errors}; transaction: {tx}") from exc
    for _, _, temp, _, _ in staged: temp.unlink(missing_ok=True)
    return {"mode": "APPLIED", **plan, "transaction": str(tx), "restored_count": len(applied), "backup_count": len(backups), "note": "Sequential replacements with rollback on detected failure; not crash-atomic."}
