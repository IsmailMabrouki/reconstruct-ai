import tempfile
import unittest
from pathlib import Path

from scripts.snapshot_store import create_snapshot, plan_restore, restore_snapshot, plan_undo_restore, undo_restore
from scripts.retention import garbage_collect, plan_gc, store_lock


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


    def test_gc_retains_shared_blobs_and_removes_only_unreferenced_content(self):
        first = create_snapshot(self.project, self.store)
        (self.project / "src" / "a.py").write_text("new A\n", encoding="utf-8")
        second = create_snapshot(self.project, self.store)
        (self.project / "src" / "b.py").write_text("new B\n", encoding="utf-8")
        third = create_snapshot(self.project, self.store)
        preview = garbage_collect(self.store, keep_last=2)
        self.assertEqual(preview["mode"], "DRY_RUN_GC")
        self.assertEqual(preview["pruned_snapshot_ids"], [first["snapshot_id"]])
        self.assertTrue((self.store / "manifests" / (first["snapshot_id"] + ".json")).is_file())
        self.assertEqual(len(list((self.store / "blobs" / "sha256").glob("*/*"))), 4)
        applied = garbage_collect(self.store, keep_last=2, apply=True)
        self.assertEqual(applied["mode"], "APPLIED_GC")
        self.assertFalse((self.store / "manifests" / (first["snapshot_id"] + ".json")).exists())
        self.assertEqual(len(list((self.store / "blobs" / "sha256").glob("*/*"))), 3)
        self.assertTrue((self.store / "manifests" / (second["snapshot_id"] + ".json")).is_file())
        self.assertTrue((self.store / "manifests" / (third["snapshot_id"] + ".json")).is_file())

    def test_gc_aborts_on_corrupt_manifest_or_referenced_blob_without_deletion(self):
        first = create_snapshot(self.project, self.store)
        (self.project / "src" / "a.py").write_text("new A\n", encoding="utf-8")
        create_snapshot(self.project, self.store)
        manifest = __import__("json").loads(Path(first["manifest"]).read_text(encoding="utf-8"))
        digest = manifest["files"]["src/a.py"]["sha256"]
        (self.store / "blobs" / "sha256" / digest[:2] / digest).write_text("corrupt", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing or corrupt"):
            garbage_collect(self.store, keep_last=1, apply=True)
        self.assertTrue(Path(first["manifest"]).is_file())

    def test_gc_dry_run_does_not_delete_and_never_touches_transactions(self):
        first = create_snapshot(self.project, self.store)
        (self.project / "src" / "a.py").write_text("new A\n", encoding="utf-8")
        create_snapshot(self.project, self.store)
        tx = self.store / "transactions" / "restore-test"
        tx.mkdir(parents=True)
        (tx / "backup.bin").write_bytes(b"keep me")
        preview = garbage_collect(self.store, keep_last=1)
        self.assertEqual(preview["mode"], "DRY_RUN_GC")
        self.assertTrue(Path(first["manifest"]).is_file())
        self.assertEqual((tx / "backup.bin").read_bytes(), b"keep me")

    def test_gc_requires_at_least_one_retained_snapshot(self):
        create_snapshot(self.project, self.store)
        with self.assertRaisesRegex(ValueError, "at least 1"):
            plan_gc(self.store, keep_last=0)

    def test_store_lock_blocks_snapshot_and_gc_writers(self):
        with store_lock(self.store):
            with self.assertRaisesRegex(RuntimeError, "locked"):
                create_snapshot(self.project, self.store)
            with self.assertRaisesRegex(RuntimeError, "locked"):
                garbage_collect(self.store, keep_last=1, apply=True)
            with self.assertRaisesRegex(RuntimeError, "locked"):
                plan_restore(self.project, self.store, next(iter((self.store / "manifests").glob("*.json"))).stem)
            with self.assertRaisesRegex(RuntimeError, "locked"):
                restore_snapshot(self.project, self.store, next(iter((self.store / "manifests").glob("*.json"))).stem)

    def test_gc_rejects_symlinked_blob_without_deleting_manifests(self):
        snap = create_snapshot(self.project, self.store)
        manifest = __import__("json").loads(Path(snap["manifest"]).read_text(encoding="utf-8"))
        digest = manifest["files"]["src/a.py"]["sha256"]
        blob = self.store / "blobs" / "sha256" / digest[:2] / digest
        outside = self.root / "outside-blob"
        outside.write_bytes(blob.read_bytes())
        blob.unlink()
        blob.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "symlink"):
            garbage_collect(self.store, keep_last=1, apply=True)
        self.assertTrue(Path(snap["manifest"]).is_file())

if __name__ == "__main__":
    unittest.main()
