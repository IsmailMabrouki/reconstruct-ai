import tempfile
import unittest
from pathlib import Path

from scripts.snapshot_store import create_snapshot, plan_restore, restore_snapshot, plan_undo_restore, undo_restore


class SnapshotStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / "project"
        self.store = self.root / "external-store"
        self.project.mkdir()
        (self.project / "src").mkdir()
        (self.project / "src" / "a.py").write_text("original A\n", encoding="utf-8")
        (self.project / "src" / "b.py").write_text("original B\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_incremental_snapshots_deduplicate_unchanged_content(self):
        first = create_snapshot(self.project, self.store)
        (self.project / "src" / "a.py").write_text("changed A\n", encoding="utf-8")
        second = create_snapshot(self.project, self.store)
        self.assertEqual(first["file_count"], 2)
        self.assertEqual(second["file_count"], 2)
        self.assertGreater(first["unique_blob_bytes_written"], 0)
        self.assertEqual(second["unique_blob_bytes_written"], len("changed A\n"))
        self.assertEqual(len(list((self.store / "blobs" / "sha256").glob("*/*"))), 3)

    def test_dry_run_and_multi_file_restore(self):
        snapshot = create_snapshot(self.project, self.store)
        (self.project / "src" / "a.py").write_text("user edit A\n", encoding="utf-8")
        (self.project / "src" / "b.py").unlink()
        plan = restore_snapshot(self.project, self.store, snapshot["snapshot_id"])
        self.assertEqual(plan["mode"], "DRY_RUN")
        self.assertEqual(plan["changed_count"], 2)
        self.assertEqual((self.project / "src" / "a.py").read_text(), "user edit A\n")
        applied = restore_snapshot(self.project, self.store, snapshot["snapshot_id"], apply=True)
        self.assertEqual(applied["restored_count"], 2)
        self.assertEqual((self.project / "src" / "a.py").read_text(), "original A\n")
        self.assertEqual((self.project / "src" / "b.py").read_text(), "original B\n")
        self.assertTrue((Path(applied["transaction"]) / "journal.json").is_file())
        self.assertTrue((Path(applied["transaction"]) / "backup" / "src" / "a.py").is_file())

    def test_selected_paths_restore_only_requested_file(self):
        snapshot = create_snapshot(self.project, self.store)
        (self.project / "src" / "a.py").write_text("new A\n")
        (self.project / "src" / "b.py").write_text("new B\n")
        restore_snapshot(self.project, self.store, snapshot["snapshot_id"], files=["src/a.py"], apply=True)
        self.assertEqual((self.project / "src" / "a.py").read_text(), "original A\n")
        self.assertEqual((self.project / "src" / "b.py").read_text(), "new B\n")

    def test_corrupt_blob_is_rejected_before_any_write(self):
        snapshot = create_snapshot(self.project, self.store)
        manifest = __import__("json").loads(Path(snapshot["manifest"]).read_text())
        digest = manifest["files"]["src/a.py"]["sha256"]
        blob = self.store / "blobs" / "sha256" / digest[:2] / digest
        blob.write_text("tampered")
        (self.project / "src" / "a.py").write_text("current A\n")
        with self.assertRaisesRegex(ValueError, "missing or corrupt"):
            plan_restore(self.project, self.store, snapshot["snapshot_id"])
        self.assertEqual((self.project / "src" / "a.py").read_text(), "current A\n")

    def test_unsafe_paths_and_symlink_targets_are_rejected(self):
        snapshot = create_snapshot(self.project, self.store)
        with self.assertRaises(ValueError):
            plan_restore(self.project, self.store, snapshot["snapshot_id"], files=["../outside"])
        outside = self.root / "outside"
        outside.mkdir()
        (self.project / "src").rename(self.project / "src-original")
        (self.project / "src").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            plan_restore(self.project, self.store, snapshot["snapshot_id"], files=["src/a.py"])


    def test_symlinked_store_directory_is_rejected(self):
        self.store.mkdir()
        outside = self.root / "outside-store"
        outside.mkdir()
        (self.store / "blobs").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink component"):
            create_snapshot(self.project, self.store)


    def test_restore_undo_restores_previous_files_and_removes_new_files(self):
        snapshot = create_snapshot(self.project, self.store)
        (self.project / "src" / "a.py").write_text("changed A\n", encoding="utf-8")
        (self.project / "src" / "b.py").unlink()
        applied = restore_snapshot(self.project, self.store, snapshot["snapshot_id"], apply=True)
        transaction_id = applied["transaction_id"]
        preview = undo_restore(self.project, self.store, transaction_id)
        self.assertEqual(preview["mode"], "DRY_RUN_UNDO")
        self.assertTrue((self.project / "src" / "a.py").read_text(encoding="utf-8") == "original A\n")
        self.assertTrue((self.project / "src" / "b.py").read_text(encoding="utf-8") == "original B\n")
        undone = undo_restore(self.project, self.store, transaction_id, apply=True)
        self.assertEqual(undone["mode"], "UNDONE")
        self.assertEqual((self.project / "src" / "a.py").read_text(encoding="utf-8"), "changed A\n")
        self.assertFalse((self.project / "src" / "b.py").exists())
        with self.assertRaisesRegex(ValueError, "already been undone"):
            plan_undo_restore(self.project, self.store, transaction_id)

    def test_undo_refuses_to_overwrite_edits_made_after_restore(self):
        snapshot = create_snapshot(self.project, self.store)
        (self.project / "src" / "a.py").write_text("changed A\n", encoding="utf-8")
        applied = restore_snapshot(self.project, self.store, snapshot["snapshot_id"], apply=True)
        (self.project / "src" / "a.py").write_text("new user edit after restore\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Target changed after restore"):
            undo_restore(self.project, self.store, applied["transaction_id"], apply=True)
        self.assertEqual((self.project / "src" / "a.py").read_text(encoding="utf-8"), "new user edit after restore\n")
        self.assertEqual((self.project / "src" / "b.py").read_text(encoding="utf-8"), "original B\n")

    def test_undo_rejects_missing_or_corrupt_pre_restore_backup(self):
        snapshot = create_snapshot(self.project, self.store)
        (self.project / "src" / "a.py").write_text("changed A\n", encoding="utf-8")
        applied = restore_snapshot(self.project, self.store, snapshot["snapshot_id"], apply=True)
        journal_path = Path(applied["transaction"]) / "journal.json"
        journal = __import__("json").loads(journal_path.read_text(encoding="utf-8"))
        backup = Path(applied["transaction"]) / journal["records"][0]["backup"]
        backup.write_text("corrupt backup\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "backup is missing or corrupt"):
            undo_restore(self.project, self.store, applied["transaction_id"], apply=True)
        self.assertEqual((self.project / "src" / "a.py").read_text(encoding="utf-8"), "original A\n")


    def test_undo_rejects_symlinked_rollback_store_before_project_writes(self):
        snapshot = create_snapshot(self.project, self.store)
        (self.project / "src" / "a.py").write_text("changed A\n", encoding="utf-8")
        applied = restore_snapshot(self.project, self.store, snapshot["snapshot_id"], apply=True)
        outside = self.root / "outside-rollback"
        outside.mkdir()
        (Path(applied["transaction"]) / "undo-rollback").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, "symlink component"):
            undo_restore(self.project, self.store, applied["transaction_id"], apply=True)
        self.assertEqual((self.project / "src" / "a.py").read_text(encoding="utf-8"), "original A\n")
        self.assertEqual(list(outside.iterdir()), [])

    def test_snapshot_store_must_be_external(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            create_snapshot(self.project, self.project / ".backup")


if __name__ == "__main__":
    unittest.main()
