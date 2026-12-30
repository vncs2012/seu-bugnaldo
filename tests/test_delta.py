import subprocess
import tempfile
import unittest
from pathlib import Path

from bugnaldo.delta import collect


class DeltaTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "repo"
        self.root.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.root / "keep.txt").write_text("same\n")
        (self.root / "change.txt").write_text("old\n")
        (self.root / "remove.txt").write_text("removed\n")
        (self.root / "history.txt").write_text("token=old-secret-value\n")
        self.git("add", ".")
        self.git("commit", "-qm", "Initial")
        self.base = self.git("rev-parse", "HEAD").stdout.decode().strip()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, check=True)

    def test_without_base_uses_explicit_file_protections(self):
        result = collect(self.root, ["change.txt", ".env", "missing.txt"], None)
        self.assertEqual(result["files"][0]["content"], "old\n")
        self.assertIn("error", result["files"][1])
        self.assertIn("error", result["files"][2])
        self.assertFalse(result["truncated"])

    def test_delta_omits_unchanged_and_includes_modification_addition_and_removal(self):
        (self.root / "change.txt").write_text("new\n")
        (self.root / "remove.txt").unlink()
        (self.root / "added.txt").write_text("added\n")
        result = collect(self.root, ["keep.txt", "change.txt", "remove.txt", "added.txt"], self.base)
        self.assertEqual(
            [item["path"] for item in result["files"]], ["change.txt", "remove.txt", "added.txt"]
        )
        by_path = {item["path"]: item for item in result["files"]}
        self.assertEqual(by_path["change.txt"]["status"], "modified")
        self.assertIn("-old", by_path["change.txt"]["diff"])
        self.assertIn("+new", by_path["change.txt"]["diff"])
        self.assertEqual(by_path["remove.txt"]["status"], "removed")
        self.assertIn("/dev/null", by_path["remove.txt"]["diff"])
        self.assertEqual(by_path["added.txt"]["status"], "added")
        self.assertIn("/dev/null", by_path["added.txt"]["diff"])
        self.assertFalse(result["truncated"])

    def test_delta_uses_working_tree_even_when_index_differs(self):
        (self.root / "change.txt").write_text("staged\n")
        self.git("add", "change.txt")
        (self.root / "change.txt").write_text("working\n")
        result = collect(self.root, ["change.txt"], self.base)
        self.assertIn("+working", result["files"][0]["diff"])
        self.assertNotIn("+staged", result["files"][0]["diff"])

    def test_unterminated_lines_remain_separate_in_diff(self):
        (self.root / "change.txt").write_text("before")
        self.git("add", "change.txt")
        self.git("commit", "-qm", "No newline base")
        base = self.git("rev-parse", "HEAD").stdout.decode().strip()
        (self.root / "change.txt").write_text("after")
        result = collect(self.root, ["change.txt"], base)
        self.assertIn("-before\n\\ No newline at end of file\n+after\n", result["files"][0]["diff"])

    def test_final_newline_is_a_change(self):
        (self.root / "change.txt").write_text("old")
        diff = collect(self.root, ["change.txt"], self.base)["files"][0]["diff"]
        self.assertIn("-old\n+old\n\\ No newline at end of file", diff)

    def test_old_side_secret_is_not_exposed(self):
        (self.root / "history.txt").write_text("clean\n")
        result = collect(self.root, ["history.txt"], self.base)
        self.assertIn("error", result["files"][0])
        self.assertNotIn("old-secret-value", str(result))

    def test_new_side_secret_and_symlink_are_not_exposed(self):
        (self.root / "change.txt").write_text("password=private-value\n")
        (self.root / "linked.txt").symlink_to(self.root / "change.txt")
        result = collect(self.root, ["change.txt", "linked.txt"], self.base)
        self.assertTrue(all("error" in item for item in result["files"]))
        self.assertNotIn("private-value", str(result))

    def test_bad_or_missing_commit_is_reported(self):
        self.assertIn("SHA completo", collect(self.root, ["change.txt"], "abc")["error"])
        missing = "f" * len(self.base)
        self.assertIn("SHA completo", collect(self.root, ["change.txt"], missing)["error"])

    def test_aggregate_output_is_bounded_and_signals_truncation(self):
        names = []
        for index in range(4):
            name = f"large{index}.txt"
            (self.root / name).write_text("a\n")
            self.git("add", name)
            names.append(name)
        self.git("commit", "-qm", "Add files")
        base = self.git("rev-parse", "HEAD").stdout.decode().strip()
        for index, name in enumerate(names):
            (self.root / name).write_text((f"line-{index}-" + "x" * 3000) + "\n")
        result = collect(self.root, names, base)
        total = sum(len(item.get("diff", "").encode()) for item in result["files"])
        self.assertLessEqual(total, 8 * 1024)
        self.assertTrue(result["truncated"])
        self.assertTrue(any(item.get("truncated") for item in result["files"]))

    def test_no_base_aggregate_output_is_bounded(self):
        names = []
        for index in range(4):
            name = f"large{index}.txt"
            (self.root / name).write_text("x" * 4096 + "\n")
            names.append(name)
        result = collect(self.root, names, None)
        total = sum(len(item.get("content", "").encode()) for item in result["files"])
        self.assertLessEqual(total, 8 * 1024)
        self.assertTrue(result["truncated"])


if __name__ == "__main__":
    unittest.main()
