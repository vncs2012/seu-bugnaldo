"""Contrato do plano adaptativo de revisão no pacote compacto do tester."""

import json
import sys

from tests.test_batch import BatchFixture


class AdaptiveTesterTests(BatchFixture):
    review_test = json.dumps(
        [
            sys.executable,
            "-B",
            "-c",
            "import unittest, a\n"
            "class TestSaldo(unittest.TestCase):\n"
            " def test_saldo(self): self.assertEqual(a.saldo, 2)\n"
            "unittest.main()",
        ]
    )

    def _tester_context(self, *args, change=None, code=0):
        state = self.lab / "run.json"
        first = self.cli(
            "orchestrate",
            "--team",
            self.team,
            "--state",
            state,
            "--task",
            "Corrigir saldo",
            "--scope",
            "a.py",
            "--accept",
            "Saldo igual a 2",
            "--mode",
            "balanced",
            "--reserve",
            "--brief",
            "--allow-edit",
        )
        (self.repo / "a.py").write_text("saldo = 2\n")
        if change:
            change()
        result = self.cli(
            "advance",
            "--team",
            self.team,
            "--state",
            state,
            "--ticket",
            first["reservation"]["ticket"],
            "--instance",
            "dev",
            "--outcome",
            "passed",
            "--summary",
            "Saldo corrigido",
            "--evidence",
            "Conferido",
            "--reserve",
            "--brief",
            "--compact",
            *args,
            code=code,
        )
        if code:
            return result
        return result["reservation"]["packet"]["context"]

    def test_compact_plan_says_to_reuse_a_passed_comparison(self):
        context = self._tester_context("--tester-plan", "--review-test", self.review_test)

        review = context["review"]
        self.assertTrue(review["checks_reusable"])
        self.assertFalse(review["rerun_checks"])
        self.assertEqual(review["recommendations"], ["reuse_passed_comparison_without_rerunning_checks"])
        self.assertEqual(review["signal"]["action"], "review")
        self.assertEqual(context["checks"]["differences"]["commands"], ["fixed"])
        self.assertNotIn("counts", context["checks"]["candidate"]["commands"][0])

    def test_compact_plan_requires_investigation_when_no_checks_were_run(self):
        review = self._tester_context()["review"]

        self.assertFalse(review["checks_reusable"])
        self.assertTrue(review["rerun_checks"])
        self.assertEqual(review["signal"]["action"], "investigate")
        self.assertEqual(review["depth"], "deep")
        self.assertIn("checks_missing", review["signal"]["reasons"])
        self.assertNotIn("recommendations", review)

    def test_compact_plan_requires_investigation_when_scope_has_gaps(self):
        (self.repo / "b.py").write_text("saldo = 9\n")
        context = self._tester_context("--tester-plan", "--review-test", self.review_test)

        review = context["review"]
        self.assertEqual(context["checks"]["status"], "passed")
        self.assertFalse(review["checks_reusable"])
        self.assertTrue(review["rerun_checks"])
        self.assertEqual(review["signal"]["action"], "investigate")
        self.assertIn("uncovered_changes", review["signal"]["reasons"])
        self.assertNotIn("b.py", json.dumps(review))

    def test_project_skill_does_not_inflate_a_single_task(self):
        self.cli("install", "--project")
        context = self._tester_context("--tester-plan", "--review-test", self.review_test, "--worker-brief")
        review = context["review"]
        self.assertEqual(review["complexity"]["changed_files"], 1)
        self.assertEqual(review["complexity"]["unknown_files"], 0)
        self.assertTrue(review["reuse"])
        self.assertEqual(review["diff_check"], "passed")
        self.assertEqual((review["base_failed"], review["candidate_passed"]), (1, 1))
        self.assertNotIn("checks", context)
        self.assertNotIn("notas.md", json.dumps(context))
        self.assertIn("Saldo igual a 2", context["acceptance"])

    def test_unowned_neighbor_stays_private_and_blocks_reuse(self):
        self.cli("install", "--project")
        (self.repo / ".agents/skills/seu-bugnaldo-publico/extra.md").write_text("local")
        context = self._tester_context("--tester-plan", "--review-test", self.review_test, "--worker-brief")
        self.assertEqual(context["review"]["scope_gaps"], 1)
        self.assertTrue(context["review"]["rerun_checks"])
        self.assertIn("checks", context)
        self.assertNotIn("extra.md", json.dumps(context))

    def test_modified_skill_is_not_an_installation_baseline(self):
        self.cli("install", "--project")
        (self.repo / ".agents/skills/seu-bugnaldo-publico/SKILL.md").write_text("alterado")
        context = self._tester_context("--tester-plan", "--review-test", self.review_test)
        self.assertGreater(context["review"]["scope_gaps"], 0)
        self.assertTrue(context["review"]["rerun_checks"])

    def test_skill_change_during_task_is_stale(self):
        self.cli("install", "--project")
        skill = self.repo / ".agents/skills/seu-bugnaldo-publico/SKILL.md"
        result = self._tester_context(change=lambda: skill.write_text("mudança"), code=2)
        self.assertIn("fora do escopo", result["error"])

    def test_staged_skill_is_still_a_tracked_change(self):
        self.cli("install", "--project")
        self.git("add", ".agents")
        context = self._tester_context("--tester-plan", "--review-test", self.review_test)
        self.assertGreater(context["review"]["scope_gaps"], 0)
        self.assertTrue(context["review"]["rerun_checks"])

    def test_whitespace_problem_keeps_full_evidence(self):
        context = self._tester_context(
            "--tester-plan", "--review-test", self.review_test, "--worker-brief",
            change=lambda: (self.repo / "a.py").write_text("saldo = 2  \n"),
        )
        self.assertEqual(context["checks"]["status"], "passed")
        self.assertEqual(context["review"]["diff_check"], "failed")
        self.assertTrue(context["review"]["rerun_checks"])
