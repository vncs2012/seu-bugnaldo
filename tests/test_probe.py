from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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

    def test_parses_unittest_and_node_test_counts(self):
        unittest_output = b"Ran 4 tests in 0.1s\nFAILED (failures=1, skipped=1)\n"
        node_output = "ℹ tests 4\nℹ pass 2\nℹ fail 1\nℹ skipped 1\nℹ cancelled 0\nℹ todo 0\n".encode()

        expected = {"total": 4, "passed": 2, "failed": 1, "skipped": 1}
        self.assertEqual(test_probe._counts(unittest_output), expected)
        self.assertEqual(test_probe._counts(node_output), expected)


if __name__ == "__main__":
    unittest.main()
