# Helper script usage

The bundled `scripts/reconstruct.py` uses only the Python standard library.

## Inspect

```bash
python scripts/reconstruct.py inspect --project .
```

Reports project markers, file counts, and Git status when Git is available. It does not print file contents.

## Snapshot

```bash
python scripts/reconstruct.py snapshot --project .
python scripts/reconstruct.py snapshot --project . --output /safe/backup/location
```

Snapshots contain file copies and a SHA-256 manifest. The helper skips symlinks, common generated/dependency folders, and common secret-bearing files (`.env*` except example/template files, private-key/certificate files, and common credentials JSON names). The default `.reconstruct` directory is excluded to avoid recursive snapshots.

## Compare

```bash
python scripts/reconstruct.py compare --project . --snapshot .reconstruct/snapshots/20261231T230000Z
```

Reports added, modified, and missing-from-project files relative to the snapshot.

## Restore one file

Preview:

```bash
python scripts/reconstruct.py restore --project . --snapshot PATH --file src/module.py
```

Apply only after reviewing and approving:

```bash
python scripts/reconstruct.py restore --project . --snapshot PATH --file src/module.py --apply
```

When applying, an existing destination file is copied to `.reconstruct/pre-restore/` first. The helper rejects absolute paths and path traversal. It restores one file only; it does not merge directories or resolve semantic conflicts.
