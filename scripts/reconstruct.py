#!/usr/bin/env python3
"""Safe project snapshot and comparison helper for Reconstruct AI.

Uses only the Python standard library. It never deletes files. Restore is
preview-only unless --apply is explicitly provided.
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
from pathlib import Path, PurePosixPath

SKIP_DIRS = {
    ".git", ".hg", ".svn", ".reconstruct", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".next", ".nuxt", ".gradle", ".idea",
    ".dart_tool", "node_modules", "vendor", "Pods", "build", "dist",
    "coverage", ".venv", "venv", "target",
}
SKIP_FILES = {".DS_Store", "Thumbs.db"}
SKIP_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"}
SKIP_SECRET_NAMES = {"credentials.json", "service-account.json", "secrets.json"}
MARKERS = {
    "package.json": "Node.js / JavaScript / TypeScript",
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "Yarn",
    "package-lock.json": "npm",
    "pyproject.toml": "Python",
    "requirements.txt": "Python",
    "Pipfile": "Python",
    "Cargo.toml": "Rust",
    "go.mod": "Go",
    "pom.xml": "Java / Maven",
    "build.gradle": "Java / Kotlin / Gradle",
    "build.gradle.kts": "Kotlin / Gradle",
    "settings.gradle.kts": "Gradle",
    "pubspec.yaml": "Flutter / Dart",
    "*.sln": ".NET solution",
    "composer.json": "PHP / Composer",
    "Gemfile": "Ruby",
    "mix.exs": "Elixir",
    "Package.swift": "Swift",
}

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def safe_rel(value: str) -> PurePosixPath:
    p = PurePosixPath(value.replace("\\", "/"))
    if p.is_absolute() or not p.parts or any(part in ("", ".", "..") for part in p.parts):
        raise ValueError("File path must be a safe project-relative path.")
    return p

def iter_files(project: Path):
    for current, dirs, files in os.walk(project, topdown=True, followlinks=False):
        current_path = Path(current)
        dirs[:] = sorted(
            d for d in dirs
            if d not in SKIP_DIRS and not (current_path / d).is_symlink()
        )
        for name in sorted(files):
            lower_name = name.lower()
            if (
                name in SKIP_FILES
                or (lower_name.startswith(".env") and lower_name not in {".env.example", ".env.template"})
                or Path(lower_name).suffix in SKIP_SUFFIXES
                or lower_name in SKIP_SECRET_NAMES
            ):
                continue
            path = current_path / name
            if path.is_symlink() or not path.is_file():
                continue
            yield path

def load_manifest(snapshot: Path):
    manifest_path = snapshot / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"Snapshot manifest not found: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if data.get("format") != "reconstruct-ai-snapshot-v1":
        raise ValueError("Unsupported or invalid snapshot format.")
    return data

def cmd_inspect(args):
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        raise SystemExit(f"Project directory does not exist: {project}")
    files = list(iter_files(project))
    markers = []
    root_names = {p.name for p in project.iterdir()}
    for marker, label in MARKERS.items():
        if marker.startswith("*."):
            suffix = marker[1:]
            if any(p.name.endswith(suffix) for p in project.iterdir()):
                markers.append(label)
        elif marker in root_names:
            markers.append(label)
    git_status = None
    if (project / ".git").exists():
        try:
            result = subprocess.run(
                ["git", "-C", str(project), "status", "--short", "--branch"],
                capture_output=True, text=True, timeout=10, check=False
            )
            git_status = result.stdout.strip() if result.returncode == 0 else "Git status unavailable"
        except (OSError, subprocess.TimeoutExpired):
            git_status = "Git status unavailable"
    print(json.dumps({
        "project": str(project),
        "file_count": len(files),
        "project_types": sorted(set(markers)),
        "git_status": git_status,
        "note": "File contents and secret values were not read or printed."
    }, indent=2))

def cmd_snapshot(args):
    project = Path(args.project).expanduser().resolve()
    if not project.is_dir():
        raise SystemExit(f"Project directory does not exist: {project}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = Path(args.output).expanduser().resolve() if args.output else project / ".reconstruct" / "snapshots"
    snapshot = base / f"snapshot-{stamp}"
    snapshot.mkdir(parents=True, exist_ok=False)
    entries = {}
    try:
        for source in iter_files(project):
            rel = source.relative_to(project)
            dest = snapshot / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)
            entries[rel.as_posix()] = sha256(dest)
        manifest = {
            "format": "reconstruct-ai-snapshot-v1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "project_root": str(project),
            "file_count": len(entries),
            "files": entries,
            "excluded_directories": sorted(SKIP_DIRS),
        }
        (snapshot / "manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )
    except Exception:
        # Leave partial snapshot for inspection; never delete automatically.
        raise
    print(json.dumps({
        "snapshot": str(snapshot),
        "file_count": len(entries),
        "manifest": str(snapshot / "manifest.json")
    }, indent=2))

def cmd_compare(args):
    project = Path(args.project).expanduser().resolve()
    snapshot = Path(args.snapshot).expanduser().resolve()
    manifest = load_manifest(snapshot)
    expected = manifest["files"]
    current = {}
    for path in iter_files(project):
        current[path.relative_to(project).as_posix()] = sha256(path)
    expected_names, current_names = set(expected), set(current)
    added = sorted(current_names - expected_names)
    missing = sorted(expected_names - current_names)
    modified = sorted(k for k in expected_names & current_names if expected[k] != current[k])
    print(json.dumps({
        "snapshot": str(snapshot),
        "project": str(project),
        "added_since_snapshot": added,
        "modified_since_snapshot": modified,
        "missing_from_project": missing,
        "counts": {"added": len(added), "modified": len(modified), "missing": len(missing)}
    }, indent=2))

def cmd_restore(args):
    project = Path(args.project).expanduser().resolve()
    snapshot = Path(args.snapshot).expanduser().resolve()
    rel = safe_rel(args.file)
    manifest = load_manifest(snapshot)
    key = rel.as_posix()
    if key not in manifest["files"]:
        raise SystemExit(f"File is not present in snapshot manifest: {key}")
    source = (snapshot / Path(*rel.parts)).resolve()
    if not source.is_file() or sha256(source) != manifest["files"][key]:
        raise SystemExit("Snapshot file is missing or its hash does not match the manifest.")
    destination = (project / Path(*rel.parts)).resolve()
    if project not in destination.parents:
        raise SystemExit("Destination escapes the project directory.")
    if not args.apply:
        print(json.dumps({
            "mode": "DRY RUN",
            "would_restore": key,
            "from_snapshot": str(source),
            "to_project": str(destination),
            "existing_destination": destination.exists(),
            "instruction": "Review this plan. Re-run with --apply only after explicit approval."
        }, indent=2))
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if not destination.is_file():
            raise SystemExit("Destination exists but is not a regular file; refusing.")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup = project / ".reconstruct" / "pre-restore" / stamp / Path(*rel.parts)
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(destination, backup)
    else:
        backup = None
    shutil.copy2(source, destination)
    print(json.dumps({
        "mode": "APPLIED",
        "restored": key,
        "backup_of_previous_destination": str(backup) if backup else None,
        "destination": str(destination),
        "sha256": sha256(destination)
    }, indent=2))

def main():
    parser = argparse.ArgumentParser(description="Safe snapshot and recovery helper.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("--project", required=True)
    p.set_defaults(func=cmd_inspect)
    p = sub.add_parser("snapshot")
    p.add_argument("--project", required=True)
    p.add_argument("--output", help="Snapshot parent directory; use a location outside the project for stronger protection.")
    p.set_defaults(func=cmd_snapshot)
    p = sub.add_parser("compare")
    p.add_argument("--project", required=True)
    p.add_argument("--snapshot", required=True)
    p.set_defaults(func=cmd_compare)
    p = sub.add_parser("restore")
    p.add_argument("--project", required=True)
    p.add_argument("--snapshot", required=True)
    p.add_argument("--file", required=True, help="Project-relative path of one file.")
    p.add_argument("--apply", action="store_true", help="Actually restore; default is dry-run.")
    p.set_defaults(func=cmd_restore)
    args = parser.parse_args()
    try:
        args.func(args)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2)

if __name__ == "__main__":
    main()
