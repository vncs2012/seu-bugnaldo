import unittest

from bugnaldo.adaptive import choose
from bugnaldo.planning import plan
from tests.test_planning import team


class AdaptivePlanningTests(unittest.TestCase):
    def setUp(self):
        self.project = team()
        self.task = "Corrigir ortografia no README"
        self.accept = ["Corrigir a frase inicial"]
        self.scope = ["README.md"]

    def choose(self, *, mode="auto", risk="auto", task=None, accept=None, scope=None):
        return choose(
            self.project,
            self.task if task is None else task,
            self.accept if accept is None else accept,
            risk,
            self.scope if scope is None else scope,
            mode,
        )

    def test_auto_uses_economic_only_when_existing_lean_guards_allow_it(self):
        decision = self.choose()
        self.assertEqual(decision["requested"], "auto")
        self.assertEqual(decision["effective"], "economic")
        self.assertTrue(decision["lean"])
        self.assertEqual(decision["risk"], "low")

        for options, expected in (
            ({"scope": ["a.py", "b.py", "c.py"]}, "balanced"),
            ({"scope": ["billing.py"]}, "balanced"),
            ({"accept": []}, "balanced"),
            ({"task": "Corrigir permissões"}, "rigorous"),
        ):
            with self.subTest(options=options, expected=expected):
                decision = self.choose(**options)
                self.assertEqual(decision["effective"], expected)
                self.assertFalse(decision["lean"])

    def test_rigorous_team_cannot_be_downgraded(self):
        self.project["mode"] = "rigorous"
        for mode in ("auto", "economic", "balanced"):
            result = plan(self.project, self.task, self.accept, mode=mode, scope=self.scope)
            self.assertEqual(result["adaptive"]["effective"], "rigorous")
            self.assertFalse(result["adaptive"]["lean"])
            self.assertIn("QA funcional", [s["responsibility"] for s in result["steps"]])

    def test_explicit_economic_falls_back_when_lean_is_not_safe(self):
        decision = self.choose(mode="economic", scope=["a.py", "b.py", "c.py"])
        self.assertEqual(decision["effective"], "balanced")
        self.assertFalse(decision["lean"])
        self.assertEqual(decision["risk"], "normal")

    def test_high_risk_always_selects_rigorous_and_preserves_review_gates(self):
        self.project["required"] = ["verificadora"]
        decision = self.choose(mode="economic", task="Corrigir permissões de acesso")
        self.assertEqual(decision["effective"], "rigorous")
        self.assertFalse(decision["lean"])
        self.assertEqual(decision["risk"], "high")

        configured = dict(self.project, mode=decision["effective"])
        result = plan(configured, "Corrigir permissões de acesso", self.accept, "auto")
        self.assertIn("verificadora", result["roles"])
        self.assertIn("revisora", result["roles"])
        self.assertIn("QA funcional", [step["responsibility"] for step in result["steps"]])
        self.assertIn("revisão independente", [step["responsibility"] for step in result["steps"]])

    def test_balanced_and_rigorous_keep_their_requested_depth(self):
        balanced = self.choose(mode="balanced")
        self.assertEqual(balanced["effective"], "balanced")
        self.assertFalse(balanced["lean"])

        self.project["required"] = ["testadora"]
        rigorous = self.choose(mode="rigorous")
        self.assertEqual(rigorous["effective"], "rigorous")
        self.assertFalse(rigorous["lean"])
        configured = dict(self.project, mode=rigorous["effective"])
        result = plan(configured, self.task, self.accept, rigorous["risk"])
        self.assertIn("testadora", result["roles"])

    def test_decision_does_not_mutate_team_and_rejects_unknown_mode(self):
        before = dict(self.project)
        self.choose()
        self.assertEqual(self.project, before)
        with self.assertRaisesRegex(ValueError, "Modo inválido"):
            self.choose(mode="cheap")


if __name__ == "__main__":
    unittest.main()
