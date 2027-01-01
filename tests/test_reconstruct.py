import json
import io
import subprocess
import shutil
import contextlib
import tempfile
import unittest
from unittest.mock import patch
from argparse import Namespace
from pathlib import Path

from scripts.reconstruct import cmd_compare, cmd_git_audit, cmd_restore, cmd_snapshot, is_secret_name, safe_rel
from scripts.git_recovery import export_blob, repository_root, unreachable_objects, summarize_ref_candidates
from scripts.git_candidates import assess_git_candidates, compare_candidates, preview_candidate_file, plan_git_bisect


class ReconstructTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / "project"
        self.project.mkdir()
        (self.project / "src").mkdir()
        (self.project / "src" / "app.py").write_text("print('v1')\n", encoding="utf-8")
        (self.project / ".env").write_text("TOKEN=do-not-copy\n", encoding="utf-8")
        (self.project / "private.pem").write_text("private-key\n", encoding="utf-8")
        self.snapshot_parent = self.root / "snapshots"

    def tearDown(self):
        self.temp.cleanup()

    def make_snapshot(self):
        cmd_snapshot(Namespace(project=str(self.project), output=str(self.snapshot_parent)))
        return next(self.snapshot_parent.iterdir())

    def test_secret_filter(self):
        self.assertTrue(is_secret_name(".env"))
        self.assertTrue(is_secret_name(".env.production"))
        self.assertTrue(is_secret_name("private.pem"))
        self.assertFalse(is_secret_name(".env.example"))
        self.assertTrue(is_secret_name("credentials.yaml"))
        self.assertTrue(is_secret_name("id_rsa"))
        self.assertTrue(is_secret_name("id_ed25519"))
        self.assertTrue(is_secret_name("private.p8"))
        self.assertTrue(is_secret_name("application_default_credentials.json"))
        self.assertFalse(is_secret_name("app.py"))

    def test_safe_relative_path_rejects_traversal_and_absolute(self):
        with self.assertRaises(ValueError):
            safe_rel("../outside.txt")
        with self.assertRaises(ValueError):
            safe_rel("/etc/passwd")
        self.assertEqual(safe_rel("src/app.py").as_posix(), "src/app.py")

    def test_snapshot_omits_common_secrets_and_has_hash_manifest(self):
        snapshot = self.make_snapshot()
        self.assertTrue((snapshot / "src" / "app.py").is_file())
        self.assertFalse((snapshot / ".env").exists())
        self.assertFalse((snapshot / "private.pem").exists())
        manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["format"], "reconstruct-ai-snapshot-v1")
        self.assertIn("src/app.py", manifest["files"])

    def test_restore_dry_run_does_not_modify_project(self):
        snapshot = self.make_snapshot()
        (self.project / "src" / "app.py").write_text("broken\n", encoding="utf-8")
        args = Namespace(project=str(self.project), snapshot=str(snapshot), file="src/app.py", apply=False)
        cmd_restore(args)
        self.assertEqual((self.project / "src" / "app.py").read_text(encoding="utf-8"), "broken\n")

    def test_apply_restore_backs_up_existing_destination(self):
        snapshot = self.make_snapshot()
        (self.project / "src" / "app.py").write_text("broken\n", encoding="utf-8")
        args = Namespace(project=str(self.project), snapshot=str(snapshot), file="src/app.py", apply=True)
        cmd_restore(args)
        self.assertEqual((self.project / "src" / "app.py").read_text(encoding="utf-8"), "print('v1')\n")
        backups = list((self.project / ".reconstruct" / "pre-restore").rglob("app.py"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "broken\n")

    def test_restore_rejects_symlink_source(self):
        snapshot = self.make_snapshot()
        link = snapshot / "src" / "linked.py"
        link.symlink_to(snapshot / "src" / "app.py")
        manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
        manifest["files"]["src/linked.py"] = manifest["files"]["src/app.py"]
        (snapshot / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        args = Namespace(project=str(self.project), snapshot=str(snapshot), file="src/linked.py", apply=False)
        with self.assertRaises(SystemExit):
            cmd_restore(args)

    def test_restore_rejects_symlink_destination(self):
        snapshot = self.make_snapshot()
        outside = self.root / "outside.txt"
        outside.write_text("keep me", encoding="utf-8")
        target = self.project / "src" / "linked.py"
        target.symlink_to(outside)
        manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
        (snapshot / "src" / "linked.py").write_text("payload", encoding="utf-8")
        import hashlib
        manifest["files"]["src/linked.py"] = hashlib.sha256(b"payload").hexdigest()
        (snapshot / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        args = Namespace(project=str(self.project), snapshot=str(snapshot), file="src/linked.py", apply=False)
        with self.assertRaises(SystemExit):
            cmd_restore(args)
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep me")

    def test_compare_reports_changes(self):
        snapshot = self.make_snapshot()
        (self.project / "src" / "app.py").write_text("changed\n", encoding="utf-8")
        (self.project / "new.txt").write_text("new\n", encoding="utf-8")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            cmd_compare(Namespace(project=str(self.project), snapshot=str(snapshot)))
        report = json.loads(output.getvalue())
        self.assertEqual(report["modified_since_snapshot"], ["src/app.py"])
        self.assertEqual(report["added_since_snapshot"], ["new.txt"])
        self.assertEqual(report["missing_from_project"], [])

    def test_safe_relative_path_rejects_dot_segments_and_windows_drives(self):
        for unsafe in ("src/./app.py", "src//app.py", r"C:\\temp\\file.py", "\x00bad", "bad\x00name.py"):
            with self.subTest(path=unsafe):
                with self.assertRaises(ValueError):
                    safe_rel(unsafe)

    def test_restore_rejects_intermediate_symlink_destination(self):
        snapshot = self.make_snapshot()
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "app.py").write_text("keep me", encoding="utf-8")
        link = self.project / "linked"
        link.symlink_to(outside, target_is_directory=True)
        manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
        (snapshot / "linked").mkdir()
        (snapshot / "linked" / "app.py").write_text("payload", encoding="utf-8")
        import hashlib
        manifest["files"]["linked/app.py"] = hashlib.sha256(b"payload").hexdigest()
        (snapshot / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        args = Namespace(project=str(self.project), snapshot=str(snapshot), file="linked/app.py", apply=False)
        with self.assertRaises(SystemExit):
            cmd_restore(args)
        self.assertEqual((outside / "app.py").read_text(encoding="utf-8"), "keep me")


    def test_load_manifest_rejects_malformed_entries(self):
        snapshot = self.make_snapshot()
        manifest_path = snapshot / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["files"]["../escape.py"] = "a" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ValueError):
            from scripts.reconstruct import load_manifest
            load_manifest(snapshot)

        manifest["files"] = {"src/app.py": "not-a-sha256"}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_manifest(snapshot)

    def test_snapshot_output_must_be_outside_project(self):
        with self.assertRaises(SystemExit):
            cmd_snapshot(Namespace(project=str(self.project), output=str(self.project / "inside")))
        # A parent directory is outside the project and is therefore permitted.
        parent = self.root / "ancestor-snapshots"
        cmd_snapshot(Namespace(project=str(self.project), output=str(parent)))
        self.assertTrue(list(parent.iterdir()))

    def test_restore_rejects_tampered_snapshot_content(self):
        snapshot = self.make_snapshot()
        (snapshot / "src" / "app.py").write_text("tampered", encoding="utf-8")
        args = Namespace(project=str(self.project), snapshot=str(snapshot), file="src/app.py", apply=False)
        with self.assertRaises(SystemExit):
            cmd_restore(args)

    def test_restore_rejects_temp_copy_tampered_during_restore(self):
        snapshot = self.make_snapshot()
        target = self.project / "src" / "app.py"
        real_copy = shutil.copy2

        def copy_then_tamper(source, destination, *args, **kwargs):
            result = real_copy(source, destination, *args, **kwargs)
            if Path(destination).name.startswith(".app.py.reconstruct-"):
                Path(destination).write_text("tampered during copy", encoding="utf-8")
            return result

        args = Namespace(project=str(self.project), snapshot=str(snapshot), file="src/app.py", apply=True)
        with patch("scripts.reconstruct.shutil.copy2", side_effect=copy_then_tamper):
            with self.assertRaisesRegex(SystemExit, "changed during restore"):
                cmd_restore(args)

        self.assertEqual(target.read_text(encoding="utf-8"), "print('v1')\n")

    def test_restore_does_not_overwrite_preexisting_temp_like_file(self):
        snapshot = self.make_snapshot()
        sentinel = self.project / "src" / ".app.py.reconstruct-tmp"
        sentinel.write_text("preserve me", encoding="utf-8")
        (self.project / "src" / "app.py").write_text("broken", encoding="utf-8")
        args = Namespace(project=str(self.project), snapshot=str(snapshot), file="src/app.py", apply=True)
        cmd_restore(args)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "preserve me")


    def test_git_audit_reports_history_and_does_not_modify_repository(self):
        repo = self.root / "git-project"
        repo.mkdir()
        (repo / "src").mkdir()
        target = repo / "src" / "module.py"
        target.write_text("print('known good')\\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "commit.gpgsign", "false"], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "src/module.py"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "Add module"], check=True, capture_output=True)
        target.unlink()
        before = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            check=True, capture_output=True, text=True,
        ).stdout
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            cmd_git_audit(Namespace(project=str(repo), file="src/module.py"))
        report = json.loads(output.getvalue())
        after = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            check=True, capture_output=True, text=True,
        ).stdout
        self.assertEqual(report["mode"], "READ_ONLY_GIT_AUDIT")
        self.assertEqual(report["path_history"]["path"], "src/module.py")
        self.assertIn("local_branches", report["ref_candidates"])
        self.assertIn("remote_tracking_branches", report["ref_candidates"])
        self.assertIn("tags", report["ref_candidates"])
        self.assertIn("stashes", report["ref_candidates"])
        self.assertTrue(any("Add module" in line for line in report["path_history"]["entries"]))
        self.assertEqual(before, after)


    def make_unreachable_git_repo(self):
        repo = self.root / "unreachable-repo"
        repo.mkdir()
        (repo / "README.md").write_text("baseline\\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "commit.gpgsign", "false"], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "Baseline"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "switch", "-c", "lost"], check=True, capture_output=True)
        (repo / "src").mkdir()
        payload = b"def recovered():\\n    return 'exact bytes'\\n"
        (repo / "src" / "recovered.py").write_bytes(payload)
        subprocess.run(["git", "-C", str(repo), "add", "src/recovered.py"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "Known good source"], check=True, capture_output=True)
        oid = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD:src/recovered.py"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        subprocess.run(["git", "-C", str(repo), "switch", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "update-ref", "-d", "refs/heads/lost"], check=True)
        return repo, oid, payload

    def test_git_recovery_finds_unreachable_blob_with_original_path(self):
        repo, oid, payload = self.make_unreachable_git_repo()
        candidates = unreachable_objects(repository_root(repo))
        match = next(item for item in candidates if item["oid"] == oid)
        self.assertEqual(match["type"], "blob")
        self.assertEqual(match["size"], len(payload))
        self.assertIn("src/recovered.py", match["paths"])
        self.assertTrue(match["recoverable"])

    def test_git_recovery_exports_exact_blob_outside_repo_without_overwrite(self):
        repo, oid, payload = self.make_unreachable_git_repo()
        output = self.root / "recovered" / "recovered.py"
        ref_before = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "refs/heads/main"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        status_before = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            check=True, capture_output=True, text=True,
        ).stdout
        report = export_blob(repo, oid, output)
        ref_after = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "refs/heads/main"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        status_after = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            check=True, capture_output=True, text=True,
        ).stdout
        self.assertEqual(ref_before, ref_after)
        self.assertEqual(status_before, status_after)
        self.assertEqual(output.read_bytes(), payload)
        self.assertEqual(report["mode"], "EXACT_GIT_BLOB_EXPORT")
        self.assertEqual(report["size_bytes"], len(payload))
        with self.assertRaises(ValueError):
            export_blob(repo, oid, output)
        self.assertEqual(output.read_bytes(), payload)
        with self.assertRaises(ValueError):
            export_blob(repo, oid, repo / "recovered.py")

    def test_git_recovery_refuses_non_blob_objects(self):
        repo, oid, payload = self.make_unreachable_git_repo()
        fsck = subprocess.run(
            ["git", "-C", str(repo), "fsck", "--full", "--no-reflogs", "--unreachable", "--no-progress"],
            check=True, capture_output=True, text=True,
        ).stdout
        commit_oid = next(line.split()[2] for line in fsck.splitlines() if len(line.split()) == 3 and line.split()[1] == "commit")
        with self.assertRaisesRegex(ValueError, "not a blob"):
            export_blob(repo, commit_oid, self.root / "not-a-blob")
        reachable_blob = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "main:README.md"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        with self.assertRaisesRegex(ValueError, "not an identified unreachable"):
            export_blob(repo, reachable_blob, self.root / "reachable-copy")



    def test_git_ref_candidate_inventory_reports_branches_tags_remotes_and_stashes(self):
        repo = self.root / "ref-inventory"
        repo.mkdir()
        (repo / "README.md").write_text("base\\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "commit.gpgsign", "false"], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "Baseline"], check=True, capture_output=True)
        baseline = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        subprocess.run(["git", "-C", str(repo), "branch", "recovery-candidate"], check=True)
        subprocess.run(["git", "-C", str(repo), "tag", "-a", "v1.0-recovery", "-m", "Known release"], check=True)
        subprocess.run(["git", "-C", str(repo), "update-ref", "refs/remotes/origin/recovery-candidate", baseline], check=True)
        (repo / "README.md").write_text("stashed change\\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "stash", "push", "-m", "candidate stash"], check=True, capture_output=True)
        before = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], check=True, capture_output=True, text=True).stdout
        report = summarize_ref_candidates(repo)
        after = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], check=True, capture_output=True, text=True).stdout
        self.assertEqual(report["current_branch"], "main")
        self.assertTrue(any(item["ref"] == "refs/heads/recovery-candidate" for item in report["local_branches"]["items"]))
        self.assertTrue(any(item["ref"] == "refs/remotes/origin/recovery-candidate" for item in report["remote_tracking_branches"]["items"]))
        self.assertTrue(any(item["ref"] == "refs/tags/v1.0-recovery" for item in report["tags"]["items"]))
        self.assertEqual(report["stashes"]["count"], 1)
        self.assertIn("candidate stash", report["stashes"]["items"][0]["subject"])
        self.assertEqual(before, after)
        self.assertNotIn("remote_url", json.dumps(report))

    def test_git_ref_candidate_inventory_is_bounded_and_validates_limits(self):
        repo = self.root / "ref-limits"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
        report = summarize_ref_candidates(repo, max_refs=1, max_stashes=1)
        self.assertFalse(report["local_branches"]["truncated"])
        with self.assertRaises(ValueError):
            summarize_ref_candidates(repo, max_refs=0)
        with self.assertRaises(ValueError):
            summarize_ref_candidates(repo, max_stashes=True)


    def test_git_ref_candidate_inventory_handles_detached_head(self):
        repo = self.root / "detached-inventory"
        repo.mkdir()
        (repo / "README.md").write_text("base\\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "Baseline"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "checkout", "--detach"], check=True, capture_output=True)
        report = summarize_ref_candidates(repo)
        self.assertIsNone(report["current_branch"])
        self.assertTrue(report["local_branches"]["items"])


    def make_candidate_repo(self):
        repo = self.root / "candidate-preview"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test User"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "commit.gpgsign", "false"], check=True)
        (repo / "src").mkdir()
        (repo / "src" / "module.py").write_text("def value():\\n    return 1\\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "Baseline implementation"], check=True, capture_output=True)
        baseline = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        subprocess.run(["git", "-C", str(repo), "switch", "-c", "candidate"], check=True, capture_output=True)
        (repo / "src" / "module.py").write_text("def value():\\n    return 2\\n", encoding="utf-8")
        (repo / "src" / "extra.py").write_text("EXTRA = True\\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "Candidate implementation"], check=True, capture_output=True)
        candidate = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        subprocess.run(["git", "-C", str(repo), "switch", "main"], check=True, capture_output=True)
        return repo, baseline, candidate

    def test_git_candidate_triage_prioritizes_exact_known_good_blob_without_claiming_trust(self):
        repo, baseline, candidate = self.make_candidate_repo()
        before = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], check=True, capture_output=True, text=True).stdout
        report = assess_git_candidates(repo, "src/module.py", candidate, known_good_ref=baseline)
        after = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], check=True, capture_output=True, text=True).stdout
        ranked = report["ranked_candidates"]
        self.assertEqual(report["mode"], "READ_ONLY_GIT_CANDIDATE_TRIAGE")
        self.assertEqual(ranked[0]["ref"], "refs/heads/main")
        self.assertTrue(ranked[0]["matches_known_good_blob"])
        self.assertEqual(ranked[0]["review_group"], 1)
        self.assertTrue(any(item["ref"] == "refs/heads/candidate" and item["review_group"] == 3 for item in ranked))
        self.assertIn("not a trust", report["ordering_policy"])
        self.assertEqual(before, after)

    def test_git_candidate_triage_groups_different_file_content_for_review(self):
        repo, baseline, candidate = self.make_candidate_repo()
        report = assess_git_candidates(repo, "src/module.py", candidate)
        ranked = report["ranked_candidates"]
        self.assertEqual(ranked[0]["ref"], "refs/heads/main")
        self.assertEqual(ranked[0]["review_group"], 2)
        self.assertTrue(ranked[0]["differs_from_incident_blob"])
        self.assertFalse(ranked[0]["matches_known_good_blob"])
        self.assertEqual(ranked[1]["review_group"], 3)

    def test_git_candidate_triage_rejects_unsafe_path_and_missing_known_good_file(self):
        repo, baseline, candidate = self.make_candidate_repo()
        with self.assertRaises(ValueError):
            assess_git_candidates(repo, "../outside.py", candidate)
        with self.assertRaisesRegex(ValueError, "does not exist"):
            assess_git_candidates(repo, "missing.py", candidate, known_good_ref=baseline)

    def test_git_candidate_compare_reports_ancestry_and_changed_paths_read_only(self):
        repo, baseline, candidate = self.make_candidate_repo()
        before = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], check=True, capture_output=True, text=True).stdout
        report = compare_candidates(repo, baseline, candidate)
        after = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], check=True, capture_output=True, text=True).stdout
        self.assertEqual(report["ancestry"]["base_only_commits"], 0)
        self.assertEqual(report["ancestry"]["candidate_only_commits"], 1)
        self.assertEqual({item["path"] for item in report["changed_paths"]}, {"src/module.py", "src/extra.py"})
        self.assertEqual(before, after)
        with self.assertRaises(ValueError):
            compare_candidates(repo, baseline, candidate, max_files=0)

    def test_git_candidate_preview_returns_exact_text_and_provenance(self):
        repo, baseline, candidate = self.make_candidate_repo()
        report = preview_candidate_file(repo, candidate, "src/module.py")
        self.assertTrue(report["previewed"])
        self.assertEqual(report["content"], "def value():\\n    return 2\\n")
        self.assertEqual(report["path_provenance"]["subject"], "Candidate implementation")
        self.assertEqual(report["candidate_commit"], candidate)
        self.assertIn("sha256", report)

    def test_git_candidate_preview_rejects_traversal_and_symlink(self):
        repo, baseline, candidate = self.make_candidate_repo()
        with self.assertRaises(ValueError):
            preview_candidate_file(repo, candidate, "../outside.py")
        (repo / "link.py").symlink_to(repo / "src" / "module.py")
        subprocess.run(["git", "-C", str(repo), "add", "link.py"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "Add symlink"], check=True, capture_output=True)
        symlink_commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        with self.assertRaisesRegex(ValueError, "symlinks"):
            preview_candidate_file(repo, symlink_commit, "link.py")

    def test_git_candidate_preview_does_not_print_binary_or_oversized_content(self):
        repo, baseline, candidate = self.make_candidate_repo()
        (repo / "binary.dat").write_bytes(bytes([0, 1]) + b"binary")
        (repo / "large.txt").write_text("x" * 128, encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "Add bounded preview fixtures"], check=True, capture_output=True)
        ref = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        binary = preview_candidate_file(repo, ref, "binary.dat")
        large = preview_candidate_file(repo, ref, "large.txt", max_bytes=32)
        self.assertFalse(binary["previewed"])
        self.assertIn("Binary", binary["reason"])
        self.assertFalse(large["previewed"])
        self.assertIn("exceeds", large["reason"])


    def test_git_bisect_plan_validates_range_and_is_read_only(self):
        repo, baseline, candidate = self.make_candidate_repo()
        for index in range(3):
            (repo / "src" / f"step{index}.txt").write_text(f"step {index}\\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", f"Intermediate {index}"], check=True, capture_output=True)
        bad = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        before_status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], check=True, capture_output=True, text=True).stdout
        before_head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout
        report = plan_git_bisect(repo, baseline, bad)
        after_status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], check=True, capture_output=True, text=True).stdout
        after_head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout
        self.assertEqual(report["mode"], "READ_ONLY_GIT_BISECT_PLAN")
        self.assertEqual(report["range"]["commit_count"], 4)
        self.assertEqual(report["range"]["estimated_checks"], 3)
        self.assertFalse(report["execution"]["started"])
        self.assertFalse(report["execution"]["tests_executed"])
        self.assertEqual(before_status, after_status)
        self.assertEqual(before_head, after_head)

    def test_git_bisect_plan_rejects_reversed_or_unrelated_boundaries(self):
        repo, baseline, candidate = self.make_candidate_repo()
        with self.assertRaisesRegex(ValueError, "ancestor"):
            plan_git_bisect(repo, candidate, baseline)
        with self.assertRaises(ValueError):
            plan_git_bisect(repo, baseline, candidate, max_commits=0)

    def test_git_bisect_plan_rejects_oversized_range(self):
        repo, baseline, candidate = self.make_candidate_repo()
        with self.assertRaisesRegex(ValueError, "exceeding"):
            plan_git_bisect(repo, baseline, candidate, max_commits=0 if False else 0)


if __name__ == "__main__":
    unittest.main()
