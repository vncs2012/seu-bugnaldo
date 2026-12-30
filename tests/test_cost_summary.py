"""Lacunas de cobertura e os dados mantidos nos relatórios compactos."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from bugnaldo import costs, usage
from bugnaldo.workspace import project_id
from tests.test_costs import COUNTS, RATES, attempt, batch, review
from tests.test_model_rates import with_model


class CostSummaryTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def state(self, steps, *, history=(), forecast=False):
        state = {
            "type": "bugnaldo-run-v1",
            "project": project_id(self.repo),
            "steps": steps,
            "history": list(history),
        }
        if forecast:
            state["forecast"] = {"expected_tokens": 2000, "suggested_budget": 3000}
        return state

    def test_individual_compact_preserves_forecast_totals_and_partial_price(self):
        state = self.state(
            {
                "s1": with_model(attempt("passed"), "requested", RATES, actual="used"),
                "s2": with_model(attempt("passed", {"input_tokens": 2, "output_tokens": 8}), "used", RATES),
                "s3": attempt("passed", None),
            },
            history=[{"id": "s3", **attempt("failed", None)}],
            forecast=True,
        )
        full = usage.summary(state, self.repo, details=True)
        compact = usage.compact(full)
        self.assertNotIn("details", compact)
        self.assertEqual(len(full["details"]), 4)
        self.assertLess(len(json.dumps(compact)), len(json.dumps(full)))
        for key in ("totals", "coverage", "origins", "observed_tokens", "observed_cost", "forecast"):
            self.assertEqual(compact[key], full[key])
        self.assertEqual(compact["observed_tokens"], 1610)
        self.assertEqual(compact["observed_cost"], "0.00355")
        self.assertEqual(compact["retries"], 1)
        self.assertEqual(compact["unmeasured_attempts"], 2)
        self.assertEqual(compact["unpriced_attempts"], 3)
        self.assertIsNone(compact["estimated_cost"])
        self.assertIsNone(compact["forecast"]["actual_tokens"])
        model, unknown = compact["by_model"]
        self.assertEqual(model["model"], "used")
        self.assertEqual(model["unpriced_attempts"], 1)
        self.assertEqual(model["unmeasured_attempts"], 0)
        self.assertEqual(model["observed_cost"], "0.00355")
        self.assertIsNone(unknown["model"])
        self.assertEqual(unknown["unmeasured_attempts"], 2)

    def test_uniform_rates_keep_partial_cost_without_model_metadata(self):
        state = self.state({"s1": attempt("passed", dict.fromkeys(COUNTS, 0)), "s2": attempt("passed", None)})
        full = usage.summary(state, self.repo, rates=RATES)
        compact = usage.compact(full)
        for data in (full, compact):
            self.assertEqual(data["observed_cost"], "0.0")
            self.assertIsNone(data["estimated_cost"])
            self.assertEqual(data["priced_attempts"], 1)
            self.assertEqual(data["unpriced_attempts"], 1)
            self.assertEqual(data["unmeasured_attempts"], 1)
            self.assertNotIn("by_model", data)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            usage.human(full)
        output = out.getvalue().lower()
        self.assertIn("custo observado · 0.0 em 1/2 tentativas", output)
        self.assertIn("tentativas sem medição de entrada ou saída 1", output)
        self.assertIn("tentativas sem preço 1", output)

    def test_batch_gaps_include_unpriced_usage_and_unmeasured_reviews(self):
        current = batch(
            estoque=self.state(
                {"s1": with_model(attempt("passed"), "dev"), "s2": {"status": "pending"}},
                history=[{"id": "s1", **with_model(attempt("failed"), "dev", RATES)}],
            )
        )
        shared = [with_model(review("first"), "reviewer", RATES), review("second", "running", None)]
        full = costs.summary(current, shared)
        for data in (full, costs.compact(full)):
            self.assertEqual(data["total"]["unpriced_attempts"], 2)
            self.assertEqual(data["total"]["unmeasured_attempts"], 1)
            self.assertEqual(data["total"]["observed_cost"], "0.00710")
            self.assertIsNone(data["total"]["estimated_cost"])
            self.assertEqual(data["tasks"][0]["subtotal"]["unpriced_attempts"], 1)
            self.assertEqual(data["rework"]["unmeasured_attempts"], 0)
            self.assertEqual(data["shared_reviews"]["additional"]["unmeasured_attempts"], 1)
            self.assertEqual(data["total"]["by_model"][-1]["unpriced_attempts"], 1)
        self.assertEqual(full["tasks"][0]["first_attempts"]["unpriced_attempts"], 0)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            costs.human(full)
        self.assertIn("tentativas sem medição de entrada ou saída 1 · tentativas sem preço 2", out.getvalue())

    def test_empty_subtotals_have_zero_gaps_and_unknown_cost(self):
        state = self.state({"s1": {"status": "pending"}})
        single = usage.summary(state, self.repo)
        grouped = costs.summary(batch(estoque=state), [])
        for data in (single, usage.compact(single), grouped["total"], costs.compact(grouped)["total"]):
            self.assertEqual(data["attempts"], 0)
            self.assertEqual(data["unpriced_attempts"], 0)
            self.assertEqual(data["unmeasured_attempts"], 0)
        self.assertIsNone(single["estimated_cost"])
        self.assertIsNone(grouped["total"]["estimated_cost"])
