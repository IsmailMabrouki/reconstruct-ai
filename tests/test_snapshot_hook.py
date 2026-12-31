import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.hooks.pre_edit_snapshot import find_project_root, handle_event
from scripts.reconstruct import create_snapshot, default_snapshot_parent
from scripts.snapshot_store import load_snapshot


class SnapshotHookTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / "project"
        (self.project / "src").mkdir(parents=True)
        (self.project / ".git").mkdir()
        self.source = self.project / "src" / "app.py"
        self.source.write_text("before edit\n", encoding="utf-8")
        self.external = self.root / "external-state"

    def test_default_snapshot_parent_is_outside_project_on_each_platform(self):
        linux = default_snapshot_parent(
            self.project,
            env={"XDG_STATE_HOME": str(self.root / "xdg")},
            home=self.root / "home",
            system="linux",
        )
        windows = default_snapshot_parent(
            self.project,
            env={"LOCALAPPDATA": str(self.root / "local-app-data")},
            home=self.root / "home",
            system="win32",
        )
        macos = default_snapshot_parent(
            self.project,
            env={},
            home=self.root / "home",
            system="darwin",
        )
        for path in (linux, windows, macos):
            self.assertNotEqual(path, self.project)
            self.assertNotIn(self.project, path.parents)
            self.assertIn("reconstruct-ai", path.parts)
        self.assertEqual(linux.parents[2], self.root / "xdg")
        self.assertEqual(windows.parents[2], self.root / "local-app-data")
        self.assertEqual(macos.parents[2], self.root / "home" / "Library" / "Application Support")

    def test_default_snapshot_is_external_and_project_scoped(self):
        with patch("scripts.reconstruct.default_snapshot_parent", return_value=self.external):
            report = create_snapshot(self.project)
        snapshot = Path(report["snapshot"])
        self.assertTrue(snapshot.is_dir())
        self.assertNotIn(self.project, snapshot.parents)
        manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["project_root"], str(self.project.resolve()))
        self.assertEqual((snapshot / "src" / "app.py").read_text(encoding="utf-8"), "before edit\n")

    def test_snapshot_names_are_unique_for_rapid_checkpoints(self):
        with patch("scripts.reconstruct.default_snapshot_parent", return_value=self.external):
            first = create_snapshot(self.project)
            second = create_snapshot(self.project)
        self.assertNotEqual(first["snapshot"], second["snapshot"])

    def test_platform_default_uses_distinct_project_identity(self):
        other = self.root / "other-project"
        other.mkdir()
        first = default_snapshot_parent(
            self.project, env={"XDG_STATE_HOME": str(self.external)},
            home=self.root / "home", system="linux",
        )
        second = default_snapshot_parent(
            other, env={"XDG_STATE_HOME": str(self.external)},
            home=self.root / "home", system="linux",
        )
        self.assertNotEqual(first, second)

    def test_hook_snapshots_before_edit_and_covers_bash(self):
        nested = self.project / "src"
        with patch("scripts.hooks.pre_edit_snapshot.default_snapshot_parent", return_value=self.external):
            result = handle_event({"tool_name": "Bash", "cwd": str(nested)})
        self.assertEqual(result["status"], "saved")
        self.assertEqual(result["tool_name"], "Bash")
        self.assertEqual(result["project"], str(self.project.resolve()))
        manifest = load_snapshot(self.external, result["snapshot_id"])
        digest = manifest["files"]["src/app.py"]["sha256"]
        blob = self.external / "blobs" / "sha256" / digest[:2] / digest
        self.source.write_text("after terminal command\n", encoding="utf-8")
        self.assertEqual(blob.read_text(encoding="utf-8"), "before edit\n")

    def test_hook_skips_read_only_tools(self):
        with patch("scripts.hooks.pre_edit_snapshot.create_cas_snapshot") as create:
            result = handle_event({"tool_name": "Read", "cwd": str(self.project)})
        self.assertEqual(result["status"], "skipped")
        create.assert_not_called()

    def test_hook_fails_closed_when_checkpoint_fails(self):
        with patch("scripts.hooks.pre_edit_snapshot.create_cas_snapshot", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                handle_event({"tool_name": "Edit", "cwd": str(self.project)})

    def test_project_root_uses_enclosing_git_root(self):
        nested = self.project / "src" / "nested"
        nested.mkdir()
        self.assertEqual(find_project_root(nested), self.project.resolve())


if __name__ == "__main__":
    unittest.main()
