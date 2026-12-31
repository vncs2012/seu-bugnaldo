from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bugnaldo import test_probe


class ProbeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Probe Test")
        self.git("config", "user.email", "probe@example.invalid")
        self.write_test("self.assertFalse(True)\n")
        self.commit()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, check=True)

    def write_test(self, assertion: str):
        (self.repo / "test_sample.py").write_text(
            "import unittest\n"
            "class SampleTests(unittest.TestCase):\n"
            "    def test_sample(self):\n"
            f"        {assertion}"
        )

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "snapshot")

    def test_compares_head_and_tracked_working_tree_and_ignores_untracked_tests(self):
        self.write_test("self.assertTrue(True)\n")
        (self.repo / "test_untracked.py").write_text(
            "import unittest\n"
            "class UntrackedTests(unittest.TestCase):\n"
            "    def test_must_not_run(self): self.fail('untracked test ran')\n"
        )

        report = test_probe.probe(
            self.repo,
            [[sys.executable, "-B", "-m", "unittest", "discover", "-p", "test_*.py"]],
            timeout=5,
        )

        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["base"]["status"], "failed")
        self.assertEqual(report["candidate"]["status"], "passed")
        self.assertEqual(report["differences"]["status"], "fixed")
        self.assertEqual(report["base"]["counts"], {"total": 1, "passed": 0, "failed": 1, "skipped": 0})
        self.assertEqual(report["candidate"]["counts"], {"total": 1, "passed": 1, "failed": 0, "skipped": 0})
        self.assertNotIn("untracked test ran", str(report))

    def test_empty_or_truncated_checks_fail_closed(self):
        for text in ("Ran 1 test in 0.1s\nOK (skipped=1)", "Ran 1 test in 0.1s\nFAILED (failures=1)"):
            report = test_probe.probe(self.repo, [[sys.executable, "-c", f"print({text!r})"]])
            self.assertEqual(report["status"], "error")
        report = test_probe.probe(
            self.repo, [[sys.executable, "-c", 'print("Ran 1 test in 0.1s\\nOK");print("a"*200000)']]
        )
        self.assertEqual(report["status"], "error")

    def test_unknown_count_result_does_not_report_pass_or_include_output(self):
        report = test_probe.probe(
            self.repo,
            [[sys.executable, "-c", "print('private-output')"]],
            timeout=5,
        )

        self.assertEqual(report["status"], "error")
        self.assertEqual(report["candidate"]["status"], "error")
        self.assertEqual(report["candidate"]["reason"], "counts_unavailable")
        self.assertNotIn("private-output", str(report))
        self.assertIsNone(report["candidate"]["counts"]["total"])

    def test_rejects_tracked_secret_paths_before_running_commands(self):
        (self.repo / ".env").write_text("ordinary placeholder\n")
        self.commit()

        report = test_probe.probe(self.repo, [[sys.executable, "-m", "unittest", "discover"]], timeout=5)

        self.assertEqual(report["status"], "error")
        self.assertEqual(report["base"]["reason"], "unsafe_path")
        self.assertNotIn("ordinary placeholder", str(report))

    def test_batch_preserves_duplicates_binary_empty_and_executable_files(self):
        for i in range(180):
            (self.repo / f"entry{i}").write_bytes(b"repeat\x00\n" if i else b"")
        (self.repo / "entry1").chmod(0o755)
        self.commit()
        head = self.git("rev-parse", "HEAD").stdout.decode().strip()
        entries = test_probe._head_entries(self.repo, head)
        target = self.repo.parent / "copy"
        with patch.object(test_probe, "_git", wraps=test_probe._git) as git:
            test_probe._copy_base(self.repo, target, entries)
        self.assertEqual([x.args[1] for x in git.call_args_list],
                         [["cat-file", "--batch-check"], ["cat-file", "--batch"]])
        for name in entries:
            self.assertEqual((target / name).read_bytes(), (self.repo / name).read_bytes())
        self.assertTrue((target / "entry1").stat().st_mode & 0o111)

    def test_bad_size_or_object_rejected_before_reading_any_blob(self):
        oid = "1" * 40
        entries = {"one": ("100644", oid)}
        for header in [b"", b"wrong blob 1\n", (oid + " tree 1\n").encode(),
                       (oid + " blob 4194305\n").encode()]:
            with self.subTest(header=header), patch.object(test_probe, "_git", return_value=header) as git:
                with self.assertRaises(ValueError):
                    list(test_probe._base_blobs(self.repo, entries))
                self.assertEqual(git.call_count, 1)
        with patch.object(test_probe, "_MAX_TREE_SIZE", 1), patch.object(
            test_probe, "_git", return_value=(oid + " blob 2\n").encode()
        ) as git:
            with self.assertRaisesRegex(ValueError, "tree_too_large"):
                list(test_probe._base_blobs(self.repo, entries))
            self.assertEqual(git.call_count, 1)

    def test_batch_rejects_extra_truncated_and_swapped_content(self):
        oid = "a" * 40
        header = (oid + " blob 1\n").encode()
        for data in [header + b"x", header + b"x\nz", header + b"xy", header.replace(b"a", b"b") + b"x\n"]:
            with patch.object(test_probe, "_git", side_effect=[header, data]):
                with self.assertRaises(ValueError):
                    list(test_probe._base_blobs(self.repo, {"one": ("100644", oid)}))

    def test_base_still_rejects_sensitive_content_after_batching(self):
        (self.repo / "data.txt").write_text("password=example-only")
        self.commit()
        (self.repo / "data.txt").write_text("clean")
        report = test_probe.probe(self.repo, [[sys.executable, "-V"]])
        self.assertEqual(report["base"]["reason"], "possible_secret")

    def test_parses_unittest_and_node_test_counts(self):
        unittest_output = b"Ran 4 tests in 0.1s\nFAILED (failures=1, skipped=1)\n"
        node_output = "ℹ tests 4\nℹ pass 2\nℹ fail 1\nℹ skipped 1\nℹ cancelled 0\nℹ todo 0\n".encode()

        expected = {"total": 4, "passed": 2, "failed": 1, "skipped": 1}
        self.assertEqual(test_probe._counts(unittest_output), expected)
        self.assertEqual(test_probe._counts(node_output), expected)


if __name__ == "__main__":
    unittest.main()
