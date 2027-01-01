#!/usr/bin/env python3
"""Safety-first project snapshot and single-file restore helper.

Python standard library only. Inspection, snapshot, and comparison are
non-destructive. Restore is dry-run unless --apply is explicitly supplied.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
import tempfile
try:  # Direct script execution and package import are both supported.
    from git_recovery import cmd_git_extract, cmd_git_recover, summarize_ref_candidates
except ModuleNotFoundError:  # Imported as scripts.reconstruct by tests.
    from scripts.git_recovery import cmd_git_extract, cmd_git_recover, summarize_ref_candidates

FORMAT = "reconstruct-ai-snapshot-v1"
SKIP_DIRS = {
    ".git", ".hg", ".svn", ".reconstruct", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".next", ".nuxt", ".gradle", ".idea",
    ".dart_tool", "node_modules", "vendor", "Pods", "build", "dist",
    "coverage", ".venv", "venv", "target",
}
SKIP_FILES = {".DS_Store", "Thumbs.db"}
SKIP_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}
SKIP_SECRET_NAMES = {
    "credentials.json", "credentials.yaml", "credentials.yml",
    "service-account.json", "service_account.json", "serviceaccount.json",
    "secrets.json", ".netrc", ".pypirc", "id_rsa", "id_ed25519",
    "id_ecdsa", "id_dsa", "gcloud.json", "application_default_credentials.json",
    "azureprofile.json",
}
MARKERS = {
    "package.json": "Node.js / JavaScript / TypeScript", "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "Yarn", "package-lock.json": "npm", "pyproject.toml": "Python",
    "requirements.txt": "Python", "Pipfile": "Python", "Cargo.toml": "Rust",
    "go.mod": "Go", "pom.xml": "Java / Maven", "build.gradle": "Java / Kotlin / Gradle",
    "build.gradle.kts": "Kotlin / Gradle", "settings.gradle.kts": "Gradle",
    "pubspec.yaml": "Flutter / Dart", "*.sln": ".NET solution",
    "composer.json": "PHP / Composer", "Gemfile": "Ruby", "mix.exs": "Elixir",
    "Package.swift": "Swift",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_rel(value: str) -> PurePosixPath:
    """Parse a portable relative path without normalizing away unsafe segments."""
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("File path must be a non-empty, valid project-relative path.")
    normalized = value.replace("\\", "/")
    windows = PureWindowsPath(value)
    raw_parts = normalized.split("/")
    if (
        normalized.startswith("/")
        or windows.drive
        or windows.root
        or any(part in ("", ".", "..") for part in raw_parts)
    ):
        raise ValueError("File path must be a safe project-relative path.")
    return PurePosixPath(*raw_parts)


def reject_symlink_components(root: Path, relative: PurePosixPath) -> None:
    """Reject symlinks in every path component, not just the final file."""
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(f"Symlink path component is not supported: {cursor}")


def is_secret_name(name: str) -> bool:
    lowered = name.lower()
    return (
        lowered in SKIP_SECRET_NAMES
        or (lowered.startswith(".env") and lowered not in {".env.example", ".env.template"})
        or Path(lowered).suffix in SKIP_SUFFIXES
        or lowered.endswith((".p8", ".mobileprovision"))
    )


def iter_files(project: Path):
    for current, dirs, files in os.walk(project, topdown=True, followlinks=False):
        current_path = Path(current)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not (current_path / d).is_symlink())
        for name in sorted(files):
            path = current_path / name
            if name in SKIP_FILES or is_secret_name(name) or path.is_symlink() or not path.is_file():
                continue
            yield path


def load_manifest(snapshot: Path):
    manifest_path = snapshot / "manifest.json"
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise ValueError(f"Snapshot manifest not found or unsafe: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if data.get("format") != FORMAT or not isinstance(data.get("files"), dict):
        raise ValueError("Unsupported or invalid snapshot format.")
    for name, digest in data["files"].items():
        safe_rel(name)
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(char not in "0123456789abcdef" for char in digest.lower())
        ):
            raise ValueError(f"Invalid SHA-256 entry in snapshot manifest: {name}")
    return data



def run_git(project: Path, command: list[str], timeout: int = 30):
    """Run a bounded, read-only Git query and return stdout or a safe error."""
    try:
        result = subprocess.run(
            ["git", "-C", str(project), *command],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)
    if result.returncode != 0:
        return None, result.stderr.strip() or f"Git exited with status {result.returncode}"
    return result.stdout, None


def cmd_git_audit(args):
    """Inventory recoverable Git history without changing the repository."""
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        raise SystemExit(f"Project directory does not exist: {project}")
    root, error = run_git(project, ["rev-parse", "--show-toplevel"])
    if error:
        raise SystemExit(f"Not a readable Git working tree: {error}")
    git_root = Path(root.strip()).resolve()

    path_history = None
    if args.file:
        rel = safe_rel(args.file)
        history, history_error = run_git(
            git_root,
            ["log", "--all", "--reflog", "--date=iso-strict",
             "--format=%H%x09%ad%x09%s", "--name-status", "--", rel.as_posix()],
        )
        path_history = {
            "path": rel.as_posix(),
            "entries": [line for line in (history or "").splitlines() if line][:200],
            "error": history_error,
        }

    reflog, reflog_error = run_git(
        git_root, ["reflog", "show", "--all", "--date=iso-strict",
                   "--format=%H%x09%gd%x09%ad%x09%gs"],
    )
    unreachable, fsck_error = run_git(
        git_root, ["fsck", "--full", "--no-reflogs", "--unreachable", "--no-progress"],
        timeout=60,
    )
    objects = []
    for line in (unreachable or "").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] in {"unreachable", "dangling"}:
            objects.append({"kind": parts[1], "oid": parts[2]})
    try:
        ref_candidates = summarize_ref_candidates(git_root)
    except (ValueError, OSError) as exc:
        ref_candidates = {"error": str(exc)}
    print(json.dumps({
        "mode": "READ_ONLY_GIT_AUDIT",
        "repository": str(git_root),
        "path_history": path_history,
        "ref_candidates": ref_candidates,
        "reflog_entries": [line for line in (reflog or "").splitlines() if line][:200],
        "unreachable_objects": objects[:500],
        "counts": {
            "reflog_entries": len((reflog or "").splitlines()),
            "unreachable_objects": len(objects),
        },
        "errors": {
            "reflog": reflog_error,
            "fsck": fsck_error,
        },
        "safety": "No Git refs, objects, index entries, or working files were modified.",
        "next_step": "Review candidate object IDs and provenance. Do not prune or rewrite Git history during recovery.",
    }, indent=2))


def cmd_inspect(args):
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        raise SystemExit(f"Project directory does not exist: {project}")
    files = list(iter_files(project))
    markers = []
    root_entries = list(project.iterdir())
    root_names = {entry.name for entry in root_entries}
    for marker, label in MARKERS.items():
        if marker.startswith("*."):
            suffix = marker[1:]
            if any(entry.name.endswith(suffix) and not entry.is_symlink() for entry in root_entries):
                markers.append(label)
        elif marker in root_names:
            markers.append(label)
    git_status = None
    if (project / ".git").exists():
        try:
            result = subprocess.run(
                ["git", "-C", str(project), "status", "--short", "--branch"],
                capture_output=True, text=True, timeout=10, check=False,
            )
            git_status = result.stdout.strip() if result.returncode == 0 else "Git status unavailable"
        except (OSError, subprocess.TimeoutExpired):
            git_status = "Git status unavailable"
    print(json.dumps({
        "project": str(project), "file_count": len(files),
        "project_types": sorted(set(markers)), "git_status": git_status,
        "note": "File contents and secret values were not printed. Secret filtering is heuristic.",
    }, indent=2))


def default_snapshot_parent(project: Path, env=None, home=None, system=None) -> Path:
    """Return a per-project snapshot location outside the project tree."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else Path(home)
    system = sys.platform if system is None else system
    project = project.expanduser().resolve()
    identity = hashlib.sha256(os.fsencode(str(project))).hexdigest()[:16]
    custom_root = env.get("RECONSTRUCT_AI_SNAPSHOT_HOME")
    if custom_root:
        return Path(custom_root).expanduser() / identity
    if system == "win32":
        base = Path(env.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
    elif system == "darwin":
        base = home / "Library" / "Application Support"
    else:
        base = Path(env.get("XDG_STATE_HOME") or (home / ".local" / "state"))
    return base / "reconstruct-ai" / "snapshots" / identity


def create_snapshot(project: Path, output_parent=None) -> dict:
    """Create a complete filtered snapshot outside the project by default."""
    project = Path(project).expanduser().resolve()
    if not project.is_dir():
        raise ValueError(f"Project directory does not exist: {project}")
    parent = (
        Path(output_parent).expanduser().resolve()
        if output_parent is not None
        else default_snapshot_parent(project)
    )
    if parent == project or project in parent.parents:
        raise ValueError("Snapshot parent must not be inside the project directory.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    parent.mkdir(parents=True, exist_ok=True)
    snapshot = parent / f"snapshot-{stamp}"
    snapshot.mkdir(parents=False, exist_ok=False)
    entries = {}
    try:
        for source in iter_files(project):
            rel = source.relative_to(project)
            destination = snapshot / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            entries[rel.as_posix()] = sha256(destination)
        manifest = {
            "format": FORMAT,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "project_root": str(project),
            "file_count": len(entries),
            "files": entries,
            "excluded_directories": sorted(SKIP_DIRS),
        }
        manifest_path = snapshot / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
    except Exception:
        shutil.rmtree(snapshot, ignore_errors=True)
        raise
    return {
        "snapshot": str(snapshot),
        "file_count": len(entries),
        "manifest": str(snapshot / "manifest.json"),
        "project": str(project),
    }


def cmd_snapshot(args):
    try:
        report = create_snapshot(Path(args.project), args.output)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(report, indent=2))


def cmd_compare(args):
    project = Path(args.project).expanduser().resolve()
    snapshot = Path(args.snapshot).expanduser().resolve()
    if not project.is_dir() or not snapshot.is_dir():
        raise SystemExit("Project and snapshot must both be directories.")
    expected = load_manifest(snapshot)["files"]
    current = {p.relative_to(project).as_posix(): sha256(p) for p in iter_files(project)}
    expected_names, current_names = set(expected), set(current)
    added = sorted(current_names - expected_names)
    missing = sorted(expected_names - current_names)
    modified = sorted(name for name in expected_names & current_names if expected[name] != current[name])
    print(json.dumps({
        "snapshot": str(snapshot), "project": str(project),
        "added_since_snapshot": added, "modified_since_snapshot": modified,
        "missing_from_project": missing,
        "counts": {"added": len(added), "modified": len(modified), "missing": len(missing)},
    }, indent=2))


def cmd_restore(args):
    project = Path(args.project).expanduser().resolve()
    snapshot = Path(args.snapshot).expanduser().resolve()
    if not project.is_dir() or not snapshot.is_dir():
        raise SystemExit("Project and snapshot must both be directories.")
    rel = safe_rel(args.file)
    key = rel.as_posix()
    manifest = load_manifest(snapshot)
    if key not in manifest["files"]:
        raise SystemExit(f"File is not present in snapshot manifest: {key}")
    source_candidate = snapshot.joinpath(*rel.parts)
    destination_candidate = project.joinpath(*rel.parts)
    try:
        reject_symlink_components(snapshot, rel)
        reject_symlink_components(project, rel)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    source = source_candidate.resolve()
    destination = destination_candidate.resolve()
    if snapshot not in source.parents or project not in destination.parents:
        raise SystemExit("Resolved source or destination escapes its root.")
    if not source.is_file() or sha256(source) != manifest["files"][key]:
        raise SystemExit("Snapshot file is missing or its hash does not match the manifest.")
    if destination.exists() and not destination.is_file():
        raise SystemExit("Destination exists but is not a regular file; refusing.")
    if not args.apply:
        print(json.dumps({
            "mode": "DRY RUN", "would_restore": key, "from_snapshot": str(source),
            "to_project": str(destination), "existing_destination": destination.exists(),
            "source_sha256": sha256(source),
            "instruction": "Review this plan. Re-run with --apply only after explicit approval.",
        }, indent=2))
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if destination.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        recovery_root = project / ".reconstruct"
        backup_root = recovery_root / "pre-restore"
        if recovery_root.is_symlink() or backup_root.is_symlink():
            raise SystemExit("Recovery backup directory contains a symlink; refusing restore.")
        backup_dir = backup_root / stamp
        backup = backup_dir / Path(*rel.parts)
        backup.parent.mkdir(parents=True, exist_ok=False)
        shutil.copy2(destination, backup)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.reconstruct-", dir=str(destination.parent)
    )
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        shutil.copy2(source, temporary)
        # Revalidate the bytes that will actually be installed. The source may
        # have changed after the initial manifest check and during the copy.
        if sha256(temporary) != manifest["files"][key]:
            raise SystemExit("Snapshot file changed during restore; refusing replacement.")
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()
    print(json.dumps({
        "mode": "APPLIED", "restored": key,
        "backup_of_previous_destination": str(backup) if backup else None,
        "destination": str(destination), "sha256": sha256(destination),
    }, indent=2))



def cmd_snapshot_cas(args):
    try:
        from snapshot_store import create_snapshot
    except ModuleNotFoundError:
        from scripts.snapshot_store import create_snapshot
    project = Path(args.project).expanduser().resolve()
    store = Path(args.store).expanduser().resolve() if args.store else default_snapshot_parent(project)
    try:
        report = create_snapshot(project, store, args.file or None)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(report, indent=2))



def cmd_undo_restore_cas(args):
    try:
        from snapshot_store import undo_restore
    except ModuleNotFoundError:
        from scripts.snapshot_store import undo_restore
    project = Path(args.project).expanduser().resolve()
    store = Path(args.store).expanduser().resolve() if args.store else default_snapshot_parent(project)
    try:
        report = undo_restore(project, store, args.transaction, args.apply)
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(report, indent=2))


def cmd_restore_cas(args):
    try:
        from snapshot_store import restore_snapshot
    except ModuleNotFoundError:
        from scripts.snapshot_store import restore_snapshot
    project = Path(args.project).expanduser().resolve()
    store = Path(args.store).expanduser().resolve() if args.store else default_snapshot_parent(project)
    try:
        report = restore_snapshot(project, store, args.snapshot, args.file or None, args.apply)
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(report, indent=2))


def cmd_gc_cas(args):
    try:
        from retention import garbage_collect
    except ModuleNotFoundError:
        from scripts.retention import garbage_collect
    store = Path(args.store).expanduser().resolve() if args.store else default_snapshot_parent(Path(args.project).expanduser().resolve())
    try:
        report = garbage_collect(store, args.keep_last, args.apply)
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc
    print(json.dumps(report, indent=2))



def cmd_git_compare(args):
    try:
        from git_candidates import compare_candidates
    except ModuleNotFoundError:
        from scripts.git_candidates import compare_candidates
    print(json.dumps(compare_candidates(args.project, args.base, args.candidate, max_files=args.max_files), indent=2))


def cmd_git_preview(args):
    try:
        from git_candidates import preview_candidate_file
    except ModuleNotFoundError:
        from scripts.git_candidates import preview_candidate_file
    print(json.dumps(preview_candidate_file(args.project, args.ref, args.file, max_bytes=args.max_bytes), indent=2))


def cmd_git_candidates(args):
    try:
        from git_candidates import assess_git_candidates
    except ModuleNotFoundError:
        from scripts.git_candidates import assess_git_candidates
    print(json.dumps(assess_git_candidates(
        args.project, args.file, args.incident_ref,
        known_good_ref=args.known_good_ref,
        max_candidates=args.max_candidates,
    ), indent=2))


def cmd_git_bisect_plan(args):
    try:
        from git_candidates import plan_git_bisect
    except ModuleNotFoundError:
        from scripts.git_candidates import plan_git_bisect
    print(json.dumps(plan_git_bisect(
        args.project, args.known_good_ref, args.known_bad_ref,
        max_commits=args.max_commits,
    ), indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Safe snapshot and recovery helper.")
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect", help="Read-only project inventory")
    inspect.add_argument("--project", required=True)
    inspect.set_defaults(func=cmd_inspect)
    snapshot = sub.add_parser("snapshot", help="Create a filtered snapshot")
    snapshot.add_argument("--project", required=True)
    snapshot.add_argument("--output", help="Snapshot parent directory outside the project")
    snapshot.set_defaults(func=cmd_snapshot)
    compare = sub.add_parser("compare", help="Compare project files with a snapshot")
    compare.add_argument("--project", required=True)
    compare.add_argument("--snapshot", required=True)
    compare.set_defaults(func=cmd_compare)
    restore = sub.add_parser("restore", help="Dry-run or apply a single-file restore")
    restore.add_argument("--project", required=True)
    restore.add_argument("--snapshot", required=True)
    restore.add_argument("--file", required=True, help="Project-relative path of one file")
    restore.add_argument("--apply", action="store_true", help="Actually restore; default is dry-run")
    restore.set_defaults(func=cmd_restore)
    snapshot_cas = sub.add_parser("snapshot-cas", help="Create a deduplicated content-addressed snapshot")
    snapshot_cas.add_argument("--project", required=True)
    snapshot_cas.add_argument("--store", help="External snapshot store (defaults to the OS-specific Reconstruct AI store)")
    snapshot_cas.add_argument("--file", action="append", help="Optional project-relative file to include; repeatable")
    snapshot_cas.set_defaults(func=cmd_snapshot_cas)
    restore_cas = sub.add_parser("restore-cas", help="Preview or apply a multi-file content-addressed restore")
    restore_cas.add_argument("--project", required=True)
    restore_cas.add_argument("--store", help="External snapshot store (defaults to the OS-specific Reconstruct AI store)")
    restore_cas.add_argument("--snapshot", required=True, help="Snapshot ID, for example snapshot-20270101T120000000000Z")
    restore_cas.add_argument("--file", action="append", help="Optional project-relative file to restore; repeatable")
    restore_cas.add_argument("--apply", action="store_true", help="Apply after reviewing the dry-run plan")
    restore_cas.set_defaults(func=cmd_restore_cas)
    undo_cas = sub.add_parser("undo-restore", help="Preview or apply a guarded undo of a completed CAS restore")
    undo_cas.add_argument("--project", required=True)
    undo_cas.add_argument("--store", help="External snapshot store (defaults to the OS-specific Reconstruct AI store)")
    undo_cas.add_argument("--transaction", required=True, help="Restore transaction ID printed by restore-cas")
    undo_cas.add_argument("--apply", action="store_true", help="Apply only after reviewing the undo preview")
    undo_cas.set_defaults(func=cmd_undo_restore_cas)
    gc_cas = sub.add_parser("gc-cas", help="Preview or apply safe CAS snapshot retention and garbage collection")
    gc_cas.add_argument("--project", required=True, help="Project used to resolve its default snapshot store")
    gc_cas.add_argument("--store", help="External snapshot store (defaults to the OS-specific Reconstruct AI store)")
    gc_cas.add_argument("--keep-last", type=int, default=20, help="Number of newest snapshots to retain (minimum 1)")
    gc_cas.add_argument("--apply", action="store_true", help="Delete pruned manifests and unreferenced blobs after reviewing preview")
    gc_cas.set_defaults(func=cmd_gc_cas)
    git_audit = sub.add_parser("git-audit", help="Read-only Git recovery-source inventory")
    git_audit.add_argument("--project", required=True)
    git_audit.add_argument("--file", help="Optional project-relative path to trace through Git history")
    git_audit.set_defaults(func=cmd_git_audit)
    git_recover = sub.add_parser("git-recover", help="Inventory exact blobs in unreachable Git objects")
    git_recover.add_argument("--project", required=True)
    git_recover.add_argument("--max-bytes", type=int, default=5 * 1024 * 1024)
    git_recover.set_defaults(func=cmd_git_recover)
    git_extract = sub.add_parser("git-extract", help="Export one exact unreachable Git blob outside the repository")
    git_extract.add_argument("--project", required=True)
    git_extract.add_argument("--oid", required=True, help="Full Git object ID of a blob")
    git_extract.add_argument("--output", required=True, help="New output file path outside the repository")
    git_extract.set_defaults(func=cmd_git_extract)
    git_compare = sub.add_parser("git-compare", help="Compare two Git recovery candidates without checkout")
    git_compare.add_argument("--project", required=True)
    git_compare.add_argument("--base", required=True, help="Base commit or ref")
    git_compare.add_argument("--candidate", required=True, help="Candidate commit or ref")
    git_compare.add_argument("--max-files", type=int, default=200)
    git_compare.set_defaults(func=cmd_git_compare)
    git_preview = sub.add_parser("git-preview", help="Preview one bounded text file from a Git candidate")
    git_preview.add_argument("--project", required=True)
    git_preview.add_argument("--ref", required=True, help="Candidate commit or ref")
    git_preview.add_argument("--file", required=True, help="Safe project-relative path")
    git_preview.add_argument("--max-bytes", type=int, default=65536)
    git_preview.set_defaults(func=cmd_git_preview)
    git_candidates = sub.add_parser("git-candidates", help="Triage path-specific Git recovery candidates without changing the repository")
    git_candidates.add_argument("--project", required=True)
    git_candidates.add_argument("--file", required=True, help="Safe project-relative path to investigate")
    git_candidates.add_argument("--incident-ref", required=True, help="Commit/ref representing the damaged or incident state")
    git_candidates.add_argument("--known-good-ref", help="Optional user-identified known-good commit/ref for exact blob matching")
    git_candidates.add_argument("--max-candidates", type=int, default=200)
    git_candidates.set_defaults(func=cmd_git_candidates)
    git_bisect_plan = sub.add_parser("git-bisect-plan", help="Plan a read-only Git regression bisect range")
    git_bisect_plan.add_argument("--project", required=True)
    git_bisect_plan.add_argument("--known-good-ref", required=True, help="User-confirmed last known-good commit/ref")
    git_bisect_plan.add_argument("--known-bad-ref", required=True, help="User-confirmed first known-bad commit/ref")
    git_bisect_plan.add_argument("--max-commits", type=int, default=100000)
    git_bisect_plan.set_defaults(func=cmd_git_bisect_plan)
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
