"""Prévia de entrevista com catálogos e equipes validados localmente."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from bugnaldo import model_preview, policy, team


def _model(name, tier, reserve, price=None, roles=None):
    item = {"id": name, "tier": tier, "reserve": reserve}
    if price is not None:
        item["rates"] = [price] * 3
    if roles is not None:
        item["roles"] = roles
    return policy._model(item)


def _role(name, capability="develop"):
    return {"id": name, "capabilities": [capability], "mission": "Missão reservada do projeto"}


class ModelPreviewTests(unittest.TestCase):
    def compose(self, roles=None):
        config = {"business": "Contexto reservado do projeto", "reuse": "independent"}
        if roles is not None:
            config["roles"] = roles
        with TemporaryDirectory() as root:
            return team.compose(Path(root), config, [], [])

    def test_preferences_route_through_the_catalog(self):
        team_config = self.compose()
        models = [
            _model("leve", 1, 10, "8"),
            _model("medio", 2, 20, "1"),
            _model("forte", 3, 30, "3"),
        ]
        expectations = {
            "economic": ["medio", "medio", "forte"],
            "balanced": ["leve", "medio", "forte"],
            "quality": ["forte", "forte", "forte"],
        }
        for preference, expected in expectations.items():
            with self.subTest(preference=preference):
                config = {"models": models, "preference": preference}
                data = model_preview.preview(team_config, config)
                self.assertIsNone(data["token_budget"])
                self.assertEqual(data["preference"], preference)
                self.assertEqual(len(data["choices"]), 13)
                self.assertFalse(data["warnings"])
                self.assertEqual(
                    [row["model"] for row in data["choices"] if row["role"] == "dev"],
                    expected,
                )
                self.assertEqual(data, model_preview.preview(team_config, config))

    def test_custom_review_role_gets_its_own_budget_and_coverage(self):
        team_config = self.compose([_role("backend"), _role("revisao", "review")])
        config = {
            "preference": "balanced",
            "token_budget": 50,
            "models": [
                _model("execucao", 2, 40, "1", ["backend"]),
                _model("revisao-local", 3, 90, roles=["revisao"]),
            ],
        }
        data = model_preview.preview(team_config, config)
        rows = {(row["role"], row["risk"]): row for row in data["choices"] if not row.get("independent")}
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows["backend", "normal"]["model"], "execucao")
        self.assertEqual(rows["backend", "normal"]["reserve"], 40)
        self.assertEqual(rows["backend", "high"]["reason"], "no_coverage")
        self.assertEqual(rows["revisao", "high"]["reason"], "insufficient_budget")
        self.assertIsNone(rows["revisao", "high"]["model"])
        self.assertEqual(rows["revisao", "high"]["reserve"], 0)
        self.assertTrue(any("Tarifas ausentes" in warning for warning in data["warnings"]))
        self.assertTrue(data["choices"][-1]["independent"])
        self.assertEqual(data["choices"][-1]["reason"], "no_coverage")

    def test_independent_review_uses_high_risk_without_task_budget(self):
        config = {
            "preference": "quality",
            "token_budget": 10,
            "models": [_model("alto", 3, 90, roles=["reviewer"])],
        }
        team_config = self.compose([_role("backend")])
        data = model_preview.preview(team_config, config)
        for row in data["choices"][:-1]:
            self.assertEqual(row["reason"], "no_coverage")
        review = data["choices"][-1]
        self.assertEqual(
            review,
            {
                "role": "reviewer",
                "risk": "high",
                "model": "alto",
                "reserve": 90,
                "reason": "preference_quality",
                "independent": True,
            },
        )
        output = io.StringIO()
        with redirect_stdout(output):
            model_preview.human(data)
        self.assertIn("Parecer independente", output.getvalue())
        self.assertIn("risco alto · alto (90 tokens)", output.getvalue())
        self.assertIn("Orçamento por tarefa de 10 tokens", output.getvalue())
        self.assertNotIn("reservad", output.getvalue())
        self.assertNotIn("reservad", json.dumps(data))
        no_review_model = dict(config, models=[_model("leve", 1, 10, "1")])
        review_gap = model_preview.preview(team_config, no_review_model)["choices"][-1]
        self.assertEqual(review_gap["reason"], "no_coverage")
        self.assertTrue(review_gap["independent"])

    def test_team_reviewer_and_independent_review_are_separate_routes(self):
        team_config = self.compose()
        config = {
            "preference": "quality",
            "token_budget": 50,
            "models": [
                _model("alto-local", 3, 50, "2", ["reviewer"]),
                _model("alto-externo", 3, 90, "1", ["reviewer"]),
            ],
        }
        data = model_preview.preview(team_config, config)
        reviews = [row for row in data["choices"] if row["role"] == "reviewer" and row["risk"] == "high"]
        self.assertEqual([row["model"] for row in reviews], ["alto-local", "alto-externo"])
        compact = model_preview.compact(data)
        self.assertEqual(compact["choices"][-1]["high"], ["alto-local", 50])
        self.assertEqual(compact["independent_review"]["choice"], ["alto-externo", 90])

    def test_large_team_summary_keeps_counts_and_independent_review(self):
        team_config = self.compose([_role(f"papel-{i:02}") for i in range(64)])
        config = {
            "preference": "balanced",
            "token_budget": 80,
            "models": [
                _model("leve", 1, 10, "1"),
                _model("medio", 2, 90, "1"),
                _model("forte", 3, 120, "1", ["reviewer"]),
            ],
        }
        data = model_preview.preview(team_config, config)
        self.assertEqual(len(data["choices"]), 193)
        summary = model_preview.compact(data)
        self.assertEqual(summary["role_count"], 64)
        self.assertEqual(summary["omitted_roles"], 60)
        self.assertEqual(summary["risk_counts"]["low"]["selected"], 64)
        self.assertEqual(summary["risk_counts"]["normal"]["insufficient_budget"], 64)
        self.assertEqual(summary["risk_counts"]["high"]["no_coverage"], 64)
        self.assertEqual(len(summary["choices"]), 4)
        self.assertEqual(
            summary["choices"][0],
            {"role": "papel-00", "low": ["leve", 10], "normal": "insufficient_budget", "high": "no_coverage"},
        )
        self.assertEqual(summary["independent_review"], {"risk": "high", "choice": ["forte", 120]})
        self.assertLess(len(json.dumps(summary).encode()), 1500)
