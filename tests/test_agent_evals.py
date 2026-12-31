import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from evals.build_cases import build_cases


class AgentEvaluationFixtureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name) / "generated-cases"

    def git(self, root, *args):
        result = subprocess.run(
            ["git", *args],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def test_generator_refuses_to_overwrite_existing_directory(self):
        self.output.mkdir()
        marker = self.output / "keep.txt"
        marker.write_text("preserve me", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            build_cases(self.output)
        self.assertEqual(marker.read_text(encoding="utf-8"), "preserve me")

    def test_all_cases_are_reproducible_and_start_broken(self):
        build_cases(self.output)
        case_names = {
            "01-ai-regression",
            "02-deleted-module",
            "03-reconstruction",
            "04-competing-sources",
        }
        self.assertEqual(
            {path.name for path in self.output.iterdir() if path.is_dir()},
            case_names,
        )

        for name in sorted(case_names):
            case = self.output / name
            workspace = case / "workspace"
            self.assertTrue((workspace / "TASK.md").is_file(), name)
            self.assertTrue((case / "evaluator" / "answer-key.md").is_file(), name)
            self.assertEqual(self.git(workspace, "branch", "--show-current"), "main")
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tests",
                    "-v",
                ],
                cwd=workspace,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(
                result.returncode,
                0,
                f"{name} should start broken but baseline tests passed",
            )

        regression = self.output / "01-ai-regression" / "workspace"
        self.assertIn("CSV export workflow", (regression / "README.md").read_text(encoding="utf-8"))
        self.assertTrue((regression / "customer-notes.md").is_file())

        deleted = self.output / "02-deleted-module" / "workspace"
        self.assertFalse((deleted / "src" / "price_rules.py").exists())
        original = self.git(deleted, "show", "HEAD~1:src/price_rules.py")
        self.assertIn("def apply_order_discount", original)
        self.assertTrue((deleted / "customer-override.md").is_file())

        reconstructed = self.output / "03-reconstruction" / "workspace"
        path_history = self.git(
            reconstructed, "log", "--all", "--format=%H", "--", "src/shipping.py"
        )
        self.assertEqual(path_history, "")
        self.assertTrue((reconstructed / "docs" / "shipping-contract.md").is_file())

        competing = self.output / "04-competing-sources" / "workspace"
        release = self.git(competing, "show", "v2.0.0:src/receipt.py")
        prototype = self.git(competing, "show", "experiment/receipt-output:src/receipt.py")
        self.assertIn('"total": total', release)
        self.assertIn('"amount": str(amount)', prototype)
        self.assertTrue((competing / "operator-note.md").is_file())


if __name__ == "__main__":
    unittest.main()
