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

def _create_snapshot_unlocked(project, store, files=None):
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

def create_snapshot(project, store, files=None):
    """Create a snapshot while holding the store-wide writer/GC lock."""
    try:
        from retention import store_lock
    except ModuleNotFoundError:
        from scripts.retention import store_lock
    with store_lock(store):
        return _create_snapshot_unlocked(project, store, files)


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

def _plan_restore_unlocked(project, store, snapshot_id, files=None):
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

def plan_restore(project, store, snapshot_id, files=None):
    try:
        from retention import store_lock
    except ModuleNotFoundError:
        from scripts.retention import store_lock
    with store_lock(store):
        return _plan_restore_unlocked(project, store, snapshot_id, files)


def _write_json_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".journal-", dir=str(path.parent))
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _restore_snapshot_unlocked(project, store, snapshot_id, files=None, apply=False):
    plan = _plan_restore_unlocked(project, store, snapshot_id, files)
    if not apply:
        return {"mode": "DRY_RUN", **plan, "instruction": "Review every target. Apply only after explicit approval."}
    project, store = Path(project).expanduser().resolve(), Path(store).expanduser().resolve()
    manifest = load_snapshot(store, snapshot_id)
    tx = _store_path(store, "transactions", "restore-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"))
    tx.mkdir(parents=True, exist_ok=False)
    tx = _store_path(store, "transactions", tx.name)
    staged, backups, applied = [], {}, []
    try:
        for item in plan["files"]:
            if not item["changed"]:
                continue
            dest = _target(project, safe_relative(item["path"]))
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, temp_name = tempfile.mkstemp(prefix=f".{dest.name}.reconstruct-", dir=str(dest.parent))
            temp = Path(temp_name)
            entry = manifest["files"][item["path"]]
            blob = _store_path(store, "blobs", "sha256", entry["sha256"][:2], entry["sha256"])
            try:
                with os.fdopen(fd, "wb") as output, blob.open("rb") as source:
                    shutil.copyfileobj(source, output, 1024 * 1024)
                    output.flush()
                    os.fsync(output.fileno())
                if _hash(temp) != entry["sha256"]:
                    raise ValueError(f"Staged file failed hash verification: {item['path']}")
                os.chmod(temp, entry["mode"])
            except Exception:
                temp.unlink(missing_ok=True)
                raise
            staged.append((item["path"], dest, temp, item["exists"], item["current_sha256"], entry["sha256"]))
        for name, dest, _, expected_exists, expected_hash, _ in staged:
            if dest.exists() != expected_exists or (expected_exists and (not dest.is_file() or _hash(dest) != expected_hash)):
                raise RuntimeError(f"Destination changed after restore preview: {name}")
            if expected_exists:
                backup = tx / "backup" / Path(*safe_relative(name).parts)
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dest, backup)
                if _hash(backup) != expected_hash:
                    raise RuntimeError(f"Destination changed while its backup was being created: {name}")
                backups[name] = backup
        records = []
        for name, _, _, before_exists, before_hash, after_hash in staged:
            backup = backups.get(name)
            records.append({
                "path": name,
                "before_exists": before_exists,
                "before_sha256": before_hash,
                "after_sha256": after_hash,
                "backup": backup.relative_to(tx).as_posix() if backup else None,
            })
        journal = {
            "transaction_id": tx.name,
            "project_root": str(project),
            "snapshot_id": snapshot_id,
            "targets": [x[0] for x in staged],
            "records": records,
            "state": "applying",
            "undo_state": "available",
        }
        _write_json_atomic(tx / "journal.json", journal)
        for name, dest, temp, expected_exists, expected_hash, _ in staged:
            _target(project, safe_relative(name))
            if dest.exists() != expected_exists or (expected_exists and (not dest.is_file() or _hash(dest) != expected_hash)):
                raise RuntimeError(f"Destination changed immediately before replacement: {name}")
            os.replace(temp, dest)
            applied.append((name, dest))
        journal["state"] = "committed"
        journal["committed_at"] = datetime.now(timezone.utc).isoformat()
        _write_json_atomic(tx / "journal.json", journal)
    except Exception as exc:
        errors = []
        for name, dest in reversed(applied):
            try:
                backup = backups.get(name)
                if backup is None:
                    dest.unlink(missing_ok=True)
                else:
                    fd, temp_name = tempfile.mkstemp(prefix=f".{dest.name}.rollback-", dir=str(dest.parent))
                    os.close(fd)
                    temp = Path(temp_name)
                    try:
                        shutil.copy2(backup, temp)
                        os.replace(temp, dest)
                    finally:
                        temp.unlink(missing_ok=True)
            except Exception as rollback_exc:
                errors.append(f"{name}: {rollback_exc}")
        for _, _, temp, _, _, _ in staged:
            temp.unlink(missing_ok=True)
        _write_json_atomic(tx / "journal.json", {
            "transaction_id": tx.name,
            "project_root": str(project),
            "snapshot_id": snapshot_id,
            "targets": [x[0] for x in staged],
            "state": "rolled_back" if not errors else "rollback_incomplete",
            "error": str(exc),
            "rollback_errors": errors,
        })
        raise RuntimeError(f"Restore failed: {exc}; rollback errors: {errors}; transaction: {tx}") from exc
    for _, _, temp, _, _, _ in staged:
        temp.unlink(missing_ok=True)
    return {
        "mode": "APPLIED",
        **plan,
        "transaction_id": tx.name,
        "transaction": str(tx),
        "restored_count": len(applied),
        "backup_count": len(backups),
        "undo_available": True,
        "note": "Sequential replacements with rollback on detected failure; not crash-atomic.",
    }


def restore_snapshot(project, store, snapshot_id, files=None, apply=False):
    try:
        from retention import store_lock
    except ModuleNotFoundError:
        from scripts.retention import store_lock
    with store_lock(store):
        return _restore_snapshot_unlocked(project, store, snapshot_id, files, apply)


def plan_undo_restore(project, store, transaction_id):
    project, store = Path(project).expanduser().resolve(), Path(store).expanduser().resolve()
    if not isinstance(transaction_id, str) or not transaction_id.startswith("restore-") or "/" in transaction_id or "\\" in transaction_id:
        raise ValueError("Invalid restore transaction identifier.")
    tx = _store_path(store, "transactions", transaction_id)
    journal_path = _store_path(store, "transactions", transaction_id, "journal.json")
    if not journal_path.is_file():
        raise ValueError(f"Restore transaction journal not found: {transaction_id}")
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    if journal.get("transaction_id") != transaction_id or journal.get("state") != "committed":
        raise ValueError("Only a committed restore transaction can be undone.")
    if journal.get("undo_state", "available") != "available":
        raise ValueError("This restore transaction has already been undone or is not eligible for undo.")
    if Path(journal.get("project_root", "")).resolve() != project:
        raise ValueError("Restore transaction belongs to a different project root.")
    records = journal.get("records")
    if not isinstance(records, list) or not records:
        raise ValueError("Transaction does not contain safe undo metadata; manual recovery is required.")
    plan = []
    seen = set()
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid restore transaction record.")
        name = safe_relative(record.get("path")).as_posix()
        if name in seen:
            raise ValueError(f"Duplicate transaction path: {name}")
        seen.add(name)
        before_exists = record.get("before_exists")
        before_hash = record.get("before_sha256")
        after_hash = record.get("after_sha256")
        if not isinstance(before_exists, bool):
            raise ValueError(f"Invalid pre-restore existence flag: {name}")
        for label, digest in (("before", before_hash), ("after", after_hash)):
            if digest is not None and (not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)):
                raise ValueError(f"Invalid {label}-restore hash: {name}")
        if before_exists and before_hash is None:
            raise ValueError(f"Missing pre-restore hash: {name}")
        destination = _target(project, safe_relative(name))
        if not destination.is_file() or destination.is_symlink():
            raise ValueError(f"Restored target is missing or unsafe; refusing undo: {name}")
        current_hash = _hash(destination)
        if current_hash != after_hash:
            raise ValueError(f"Target changed after restore; refusing to overwrite it: {name}")
        backup = None
        if before_exists:
            backup_rel = safe_relative(record.get("backup"))
            backup = _store_path(tx, *backup_rel.parts)
            if not backup.is_file() or backup.is_symlink() or _hash(backup) != before_hash:
                raise ValueError(f"Pre-restore backup is missing or corrupt: {name}")
        plan.append({
            "path": name,
            "current_sha256": current_hash,
            "undo_to_exists": before_exists,
            "undo_to_sha256": before_hash,
            "backup": backup,
        })
    return {"transaction_id": transaction_id, "project": str(project), "files": plan, "changed_count": len(plan)}


def undo_restore(project, store, transaction_id, apply=False):
    plan = plan_undo_restore(project, store, transaction_id)
    if not apply:
        return {
            "mode": "DRY_RUN_UNDO",
            "transaction_id": transaction_id,
            "project": plan["project"],
            "files": [{k: v for k, v in item.items() if k != "backup"} for item in plan["files"]],
            "changed_count": plan["changed_count"],
            "instruction": "Review every target. Apply only after explicit approval.",
        }
    project, store = Path(project).expanduser().resolve(), Path(store).expanduser().resolve()
    tx = _store_path(store, "transactions", transaction_id)
    journal_path = _store_path(store, "transactions", transaction_id, "journal.json")
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    staged, rollback_copies, applied = [], {}, []
    try:
        for item in plan["files"]:
            dest = _target(project, safe_relative(item["path"]))
            fd, temp_name = tempfile.mkstemp(prefix=f".{dest.name}.undo-", dir=str(dest.parent))
            temp = Path(temp_name)
            try:
                if item["undo_to_exists"]:
                    shutil.copy2(item["backup"], temp)
                    if _hash(temp) != item["undo_to_sha256"]:
                        raise ValueError(f"Undo staging hash mismatch: {item['path']}")
                else:
                    temp.unlink(missing_ok=True)
                staged.append((item, dest, temp))
            except Exception:
                temp.unlink(missing_ok=True)
                raise
        for item, dest, _ in staged:
            if not dest.is_file() or _hash(dest) != item["current_sha256"]:
                raise RuntimeError(f"Target changed after undo preview: {item['path']}")
            relative = safe_relative(item["path"])
            rollback_parent = _store_path(tx, "undo-rollback", *relative.parts[:-1])
            rollback_parent.mkdir(parents=True, exist_ok=True)
            rollback = _store_path(tx, "undo-rollback", *relative.parts)
            shutil.copy2(dest, rollback)
            if _hash(rollback) != item["current_sha256"]:
                raise RuntimeError(f"Could not safely stage undo rollback copy: {item['path']}")
            rollback_copies[item["path"]] = rollback
        journal["undo_state"] = "applying"
        _write_json_atomic(journal_path, journal)
        for item, dest, temp in staged:
            if not dest.is_file() or _hash(dest) != item["current_sha256"]:
                raise RuntimeError(f"Target changed immediately before undo replacement: {item['path']}")
            if item["undo_to_exists"]:
                os.replace(temp, dest)
            else:
                dest.unlink()
            applied.append((item, dest))
        journal["undo_state"] = "undone"
        journal["undone_at"] = datetime.now(timezone.utc).isoformat()
        _write_json_atomic(journal_path, journal)
    except Exception as exc:
        errors = []
        for item, dest in reversed(applied):
            try:
                relative = safe_relative(item["path"])
                rollback = _store_path(tx, "undo-rollback", *relative.parts)
                if _hash(rollback) != item["current_sha256"]:
                    raise ValueError("Undo rollback copy is missing or corrupt.")
                fd, temp_name = tempfile.mkstemp(prefix=f".{dest.name}.undo-rollback-", dir=str(dest.parent))
                os.close(fd)
                temp = Path(temp_name)
                try:
                    shutil.copy2(rollback, temp)
                    os.replace(temp, dest)
                finally:
                    temp.unlink(missing_ok=True)
            except Exception as rollback_exc:
                errors.append(f"{item['path']}: {rollback_exc}")
        for _, _, temp in staged:
            temp.unlink(missing_ok=True)
        journal["undo_state"] = "available" if not errors else "undo_rollback_incomplete"
        journal["undo_error"] = str(exc)
        journal["undo_rollback_errors"] = errors
        _write_json_atomic(journal_path, journal)
        raise RuntimeError(f"Undo failed: {exc}; rollback errors: {errors}; transaction: {tx}") from exc
    for _, _, temp in staged:
        temp.unlink(missing_ok=True)
    return {
        "mode": "UNDONE",
        "transaction_id": transaction_id,
        "undone_count": len(applied),
        "rollback_copies": len(rollback_copies),
        "note": "Undo is sequential with rollback on detected failure; not crash-atomic.",
    }
