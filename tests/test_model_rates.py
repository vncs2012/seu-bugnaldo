"""Tarifas registradas por tentativa nas consultas de uso e do lote."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from bugnaldo import costs, usage
from bugnaldo.workspace import project_id
from tests.test_costs import COUNTS, RATES, attempt, batch, review

FAST = ["2", "0.5", "4"]
LARGE = ["4", "1", "8"]


def with_model(entry, model, rates=None, *, actual=None):
    entry["metrics"]["model"] = model
    if actual is not None:
        entry["metrics"]["actual_model"] = actual
    if rates is not None:
        entry["metrics"]["rates"] = rates
    return entry


class ModelRatesTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def run_usage(self, steps, history=(), **options):
        state = {
            "type": "bugnaldo-run-v1",
            "project": project_id(self.repo),
            "history": list(history),
            "steps": steps,
        }
        return usage.summary(state, self.repo, **options)

    def test_usage_sums_rate_snapshots_even_for_the_same_model(self):
        data = self.run_usage(
            {"s1": with_model(attempt("passed"), "modelo-r1", LARGE)},
            [{"id": "s1", **with_model(attempt("failed"), "modelo-r1", FAST)}],
            details=True,
        )
        self.assertEqual(data["estimated_cost"], "0.01065")
        self.assertEqual(data["priced_attempts"], 2)
        self.assertEqual(data["by_model"][0]["estimated_cost"], "0.01065")
        self.assertEqual(data["by_model"][0]["model"], "modelo-r1")
        self.assertEqual(data["by_model"][0]["totals"]["reasoning_output_tokens"], 60)
        self.assertEqual([item["estimated_cost"] for item in data["details"]], ["0.00355", "0.0071"])
        self.assertEqual([item["rates"] for item in data["details"]], [FAST, LARGE])

    def test_usage_reports_partial_pricing_and_an_unknown_bucket(self):
        steps = {
            "s1": with_model(attempt("passed"), "modelo-r1", LARGE, actual="modelo-r2"),
            "s2": with_model(attempt("passed"), "modelo-sem-tarifa"),
            "s3": attempt("passed"),
            "s4": with_model(attempt("passed", {"input_tokens": 2, "output_tokens": 8}), "modelo-r2", LARGE),
        }
        data = self.run_usage(steps, details=True)
        self.assertEqual(data["coverage"], "complete")
        self.assertIsNone(data["estimated_cost"])
        self.assertEqual(data["observed_cost"], "0.0071")
        self.assertEqual(data["priced_attempts"], 1)
        self.assertEqual(
            [item["model"] for item in data["by_model"]], ["modelo-r2", "modelo-sem-tarifa", None]
        )
        self.assertEqual(data["by_model"][0]["attempts"], 2)
        self.assertEqual(data["by_model"][0]["observed_cost"], "0.0071")
        self.assertIsNone(data["by_model"][0]["estimated_cost"])
        self.assertEqual(data["by_model"][-1]["observed_tokens"], 1600)
        self.assertEqual(data["details"][0]["model"], "modelo-r1")
        self.assertEqual(data["details"][0]["actual_model"], "modelo-r2")

        simulated = self.run_usage(steps, rates=RATES, details=True)
        self.assertEqual(simulated["priced_attempts"], 3)
        self.assertEqual(simulated["observed_cost"], "0.01065")
        self.assertEqual(simulated["details"][0]["estimated_cost"], "0.00355")
        self.assertEqual(simulated["details"][0]["rates"], LARGE)
        self.assertEqual(simulated["by_model"][-1]["estimated_cost"], "0.00355")

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            usage.human(data)
        self.assertIn("modelo solicitado modelo-r1 · modelo informado modelo-r2", output.getvalue())
        self.assertIn("Custo observado · 0.0071 em 1/4 tentativas", output.getvalue())

    def test_batch_applies_snapshot_to_rework_and_independent_reviews(self):
        history = [{"id": "s1", **with_model(attempt("failed"), "modelo-r1", FAST)}]
        current = batch(
            estoque={
                "history": history,
                "steps": {"s1": with_model(attempt("passed"), "modelo-r2", LARGE)},
            },
        )
        reviews = [
            with_model(review("first", "failed"), "modelo-r1", LARGE, actual="modelo-r2"),
            review("second", "running", None),
        ]
        data = costs.summary(current, reviews, details=True)
        self.assertEqual(data["tasks"][0]["subtotal"]["estimated_cost"], "0.01065")
        self.assertEqual(data["tasks"][0]["first_attempts"]["estimated_cost"], "0.00355")
        self.assertEqual(data["tasks"][0]["rework"]["estimated_cost"], "0.0071")
        self.assertEqual(data["rework"]["estimated_cost"], "0.0071")
        self.assertEqual(data["shared_reviews"]["details"][0]["actual_model"], "modelo-r2")
        self.assertEqual(data["shared_reviews"]["details"][0]["estimated_cost"], "0.0071")
        self.assertEqual(data["shared_reviews"]["subtotal"]["observed_cost"], "0.0071")
        self.assertIsNone(data["shared_reviews"]["additional"]["observed_cost"])
        self.assertIsNone(data["total"]["estimated_cost"])
        self.assertEqual(data["total"]["observed_cost"], "0.01775")
        models = data["total"]["by_model"]
        self.assertEqual([item["model"] for item in models], ["modelo-r1", "modelo-r2", None])
        self.assertEqual(models[1]["estimated_cost"], "0.0142")
        self.assertEqual(models[-1]["attempts"], 1)
        compact = costs.compact(data)["total"]
        self.assertEqual(compact["observed_cost"], "0.01775")
        self.assertEqual(compact["by_model"][1]["estimated_cost"], "0.0142")
        self.assertIsNone(compact["by_model"][-1]["model"])

    def test_complete_zero_is_observed_and_old_state_keeps_its_shape(self):
        zero = dict.fromkeys(COUNTS, 0)
        data = self.run_usage({"s1": with_model(attempt("passed", zero), "modelo-r1", FAST)})
        self.assertEqual(data["priced_attempts"], 1)
        self.assertEqual(data["estimated_cost"], "0.0")

        old = self.run_usage({"s1": attempt("passed")}, details=True, rates=RATES)
        self.assertNotIn("by_model", old)
        self.assertNotIn("observed_cost", old)
        self.assertNotIn("estimated_cost", old["details"][0])
        self.assertEqual(old["estimated_cost"], "0.00355")

    def test_rejects_invalid_model_metadata_without_echoing_it(self):
        for fields in (
            {"model": "modelo r1"},
            {"model": "sk-falso123"},
            {"model": "modelo-r1", "actual_model": []},
            {"model": "modelo-r1", "rates": ["1", "NaN", "2"]},
            {"model": "modelo-r1", "rates": []},
            {"model": "modelo-r1", "rates": "123"},
            {"rates": FAST},
        ):
            entry = attempt("passed")
            entry["metrics"].update(fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError) as error:
                self.run_usage({"s1": entry})
            self.assertNotIn("sk-falso123", str(error.exception))
