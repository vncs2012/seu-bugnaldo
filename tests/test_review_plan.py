"""Planos de revisão com repositórios Git descartáveis."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from bugnaldo.review_plan import review_plan


class ReviewPlanTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Plan Test")
        self.git("config", "user.email", "plan-test@example.invalid")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True)

    def commit(self, files: dict[str, str]):
        for name, content in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        self.git("add", "--", *files)
        self.git("commit", "-qm", "base")

    def test_diff_includes_untracked_files_and_scope_gaps_hide_names(self):
        self.commit({"src/old.py": "before = 1\n"})
        (self.repo / "src/old.py").write_text("before = 1\nafter = 2\n")
        (self.repo / "new.py").write_text("new_value = 3\n")
        (self.repo / "credentials-private.py").write_text("private = True\n")

        plan = review_plan(self.repo, ["src/old.py"], "low", {"status": "passed"})

        self.assertEqual(plan["review_paths"], ["src/old.py"])
        self.assertEqual(plan["scope_gaps"], 2)
        self.assertFalse(plan["coverage_complete"])
        self.assertEqual(plan["complexity"]["changed_files"], 3)
        self.assertEqual(plan["complexity"]["added_lines"], 1)
        self.assertEqual(plan["complexity"]["removed_lines"], 0)
        self.assertEqual(plan["complexity"]["unknown_files"], 2)
        self.assertEqual(plan["depth"], "deep")
        self.assertFalse(plan["checks_reusable"])
        self.assertTrue(plan["rerun_checks"])
        self.assertTrue(plan["request_excerpts_on_demand"])
        self.assertNotIn("new.py", str(plan))
        self.assertNotIn("credentials-private.py", str(plan))
        self.assertNotIn("approved", plan)

    def test_high_risk_requires_deep_review_without_reexecuting_valid_checks(self):
        self.commit({"one.py": "value = 1\n"})
        (self.repo / "one.py").write_text("value = 2\n")

        plan = review_plan(self.repo, ["one.py"], "high", {"status": "passed"})

        self.assertEqual(plan["depth"], "deep")
        self.assertTrue(plan["checks_reusable"])
        self.assertFalse(plan["rerun_checks"])

    def test_untracked_in_scope_requires_more_evidence(self):
        self.commit({"one.py": "a = 1\n"})
        (self.repo / "two.py").write_text("b = 2\n")
        plan = review_plan(self.repo, ["two.py"], "normal", {"status": "passed"})
        self.assertFalse(plan["checks_reusable"])
        self.assertEqual(plan["depth"], "deep")

    def test_normal_risk_has_at_least_standard_depth(self):
        self.commit({"one.py": "value = 1\n"})

        plan = review_plan(self.repo, ["one.py"], "normal", {"status": "passed"})

        self.assertEqual(plan["depth"], "standard")
        self.assertNotIn("risk_input_valid", plan)

    def test_small_complete_diff_reuses_passed_comparison(self):
        self.commit({"one.py": "value = 1\n"})
        (self.repo / "one.py").write_text("value = 2\n")

        plan = review_plan(self.repo, ["one.py"], "low", {"status": "passed"})

        self.assertEqual(plan["depth"], "focused")
        self.assertTrue(plan["checks_reusable"])
        self.assertIn("reuse_passed_comparison_without_rerunning_checks", plan["recommendations"])

    def test_failed_or_missing_check_evidence_cannot_be_reused(self):
        self.commit({"one.py": "value = 1\n"})
        (self.repo / "one.py").write_text("value = 2\n")

        for checks in ({"status": "failed"}, None, {"status": "passed-with-warning"}):
            with self.subTest(checks=checks):
                plan = review_plan(self.repo, ["one.py"], "low", checks)
                self.assertTrue(plan["coverage_complete"])
                self.assertFalse(plan["checks_reusable"])
                self.assertTrue(plan["rerun_checks"])
                self.assertEqual(plan["depth"], "deep")

    def test_invalid_scope_and_git_failure_fail_closed(self):
        self.commit({"one.py": "value = 1\n"})
        (self.repo / "one.py").write_text("value = 2\n")
        bad_scope = review_plan(self.repo, ["../outside.py"], "low")
        self.assertFalse(bad_scope["coverage_complete"])
        self.assertEqual(bad_scope["depth"], "deep")
        self.assertTrue(bad_scope["scope_input_valid"] is False)
        self.assertEqual(bad_scope["review_paths"], [])

        empty = self.repo.parent / "not-a-git-repository"
        empty.mkdir()
        self.addCleanup(empty.rmdir)
        failed = review_plan(empty, ["one.py"], "low", {"status": "passed"})
        self.assertFalse(failed["coverage_complete"])
        self.assertFalse(failed["checks_reusable"])
        self.assertTrue(failed["rerun_checks"])
        self.assertEqual(failed["depth"], "deep")
        self.assertEqual(failed["error"], "git_diff_unavailable")

    def test_invalid_risk_fails_closed(self):
        self.commit({"one.py": "value = 1\n"})

        plan = review_plan(self.repo, ["one.py"], "unknown")

        self.assertEqual(plan["depth"], "deep")
        self.assertFalse(plan["risk_input_valid"])


if __name__ == "__main__":
    unittest.main()
