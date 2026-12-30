import argparse
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bugnaldo import evidence


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        for filename in ("staged.txt", "unstaged.txt"):
            self.repo.joinpath(filename).write_text("initial\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Initial")

        parser = argparse.ArgumentParser()
        actions = parser.add_subparsers()
        evidence.add_parser(actions, self.command)
        self.parser = parser

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, check=True)

    @staticmethod
    def command(actions, name, help_text):
        parser = actions.add_parser(name, help=help_text)
        parser.add_argument("--repo", type=Path, required=True)
        return parser

    def collect(self, *args):
        return evidence.run(self.parser.parse_args(["evidence", "--repo", str(self.repo), *args]))

    def test_compact_hides_only_empty_successes(self):
        data = evidence.compact(self.collect("--file", "staged.txt"))
        self.assertFalse(data["failed"])
        self.assertEqual(data["git"], {})
        self.assertEqual(data["files"][0]["content"], "initial\n")
        self.repo.joinpath("staged.txt").write_text("bad  \n")
        data = evidence.compact(self.collect("--file", "../no"))
        self.assertTrue(data["failed"])
        self.assertIn("diff_check_unstaged", data["git"])
        self.assertIn("error", data["files"][0])

    def test_reports_index_and_working_tree(self):
        self.repo.joinpath("staged.txt").write_text("staged  \n")
        self.git("add", "staged.txt")
        self.repo.joinpath("unstaged.txt").write_text("unstaged\n")
        self.repo.joinpath("extra.txt").write_text("extra\n")

        result = self.collect("--file", "extra.txt")
        self.assertIn("M  staged.txt", result["git_status"]["output"])
        self.assertIn(" M unstaged.txt", result["git_status"]["output"])
        self.assertIn("?? extra.txt", result["git_status"]["output"])
        self.assertIn("staged.txt", result["diff_stat"]["staged"]["output"])
        self.assertIn("unstaged.txt", result["diff_stat"]["unstaged"]["output"])
        self.assertEqual(result["diff_check"]["staged"]["status"], "failed")
        self.assertEqual(result["diff_check"]["unstaged"]["status"], "passed")
        self.assertEqual(result["files"], [{"path": "extra.txt", "content": "extra\n", "truncated": False}])
        self.assertIsNone(result["test"])

    def test_files_reject_links_secrets_and_traversal(self):
        outside = self.root / "outside.txt"
        outside.write_text("outside\n")
        (self.repo / "linked.txt").symlink_to(outside)
        (self.repo / "linked-dir").symlink_to(self.root, target_is_directory=True)
        (self.repo / ".env").write_text("example-data\n")
        (self.repo / "settings.txt").write_text("a" * 5000 + "\npassword=sensitive-value\n")
        (self.repo / "large.txt").write_text("b" * 5000)
        names = (
            "linked.txt",
            "linked-dir/outside.txt",
            "../outside.txt",
            ".env",
            "settings.txt",
            "large.txt",
        )
        result = self.collect(*(argument for name in names for argument in ("--file", name)))["files"]
        self.assertTrue(all("error" in item for item in result[:-1]))
        self.assertNotIn("sensitive-value", str(result))
        self.assertTrue(result[-1]["truncated"])
        self.assertEqual(len(result[-1]["content"]), 4096)

    def test_check_uses_literal_arguments_and_bounds_output(self):
        with self.assertRaisesRegex(ValueError, "após --"):
            self.collect(sys.executable, "-c", "pass")
        result = self.collect(
            "--",
            sys.executable,
            "-c",
            "import sys; print(sys.argv[1]); print('z' * 20000); sys.exit(3)",
            "x; echo expanded",
        )["test"]
        self.assertEqual(result["exit_code"], 3)
        self.assertEqual(result["output"], "x; echo expanded")
        self.assertTrue(result["truncated"])
        self.assertEqual(result["status"], "failed")

    def test_check_stops_on_timeout(self):
        result = self.collect("--timeout", "1", "--", sys.executable, "-c", "import time; time.sleep(10)")
        self.assertEqual(result["test"]["status"], "timeout")

    def test_git_does_not_run_checkout_clean_filter(self):
        self.git("config", "filter.probe.clean", "touch filter-ran; cat")
        (self.repo / ".gitattributes").write_text("*.txt filter=probe\n")
        (self.repo / "unstaged.txt").write_text("changed\n")
        result = self.collect()
        self.assertIn("unstaged.txt", result["diff_stat"]["unstaged"]["output"])
        self.assertFalse((self.repo / "filter-ran").exists())
