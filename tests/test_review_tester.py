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

    def _tester_context(self, *args):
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
        )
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
