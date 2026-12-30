"""Consumo por etapa, retrabalho e revisões compartilhadas."""

import contextlib
import io
import json
import unittest
from types import SimpleNamespace

from bugnaldo import costs

COUNTS = {
    "input_tokens": 1200,
    "cached_input_tokens": 300,
    "output_tokens": 400,
    "reasoning_output_tokens": 30,
}
RATES = ["2", "0.5", "4"]


def attempt(status, counts=COUNTS, *, role="dev", origin="codex-exec"):
    metrics = {"role": role, "elapsed_ms": 5}
    if counts is not None:
        metrics.update(usage=counts, origin=origin)
    return {"status": status, "metrics": metrics, "result": {"summary": "texto privado"}}


def batch(**jobs):
    return SimpleNamespace(jobs={key: SimpleNamespace(state=state) for key, state in jobs.items()})


def review(revision, status="passed", counts=COUNTS, origin="codex-exec"):
    return {"revision": revision, **attempt(status, counts, role="reviewer", origin=origin)}


class CostsTests(unittest.TestCase):
    def test_first_attempts_rework_and_shared_reviews_reconcile(self):
        current = batch(
            estoque={
                "history": [
                    {"id": "s1", **attempt("failed")},
                    {"id": "s1", **attempt("passed"), "rework": "old-revision"},
                    {"id": "s2", **attempt("passed", role="tester"), "rework": "old-revision"},
                ],
                "steps": {
                    "s1": attempt("passed"),
                    "s2": attempt("passed", role="tester"),
                    "s3": {"status": "pending"},
                },
            },
            pedidos={
                "history": [],
                "steps": {"s1": attempt("passed", origin="client-reported")},
            },
        )
        shared = [review("old-revision", "failed"), review("new-revision", origin="client-reported")]
        data = costs.summary(current, shared, details=True, rates=RATES)
        first, second = data["tasks"]

        self.assertEqual(first["id"], "estoque")
        self.assertEqual(first["subtotal"]["attempts"], 5)
        self.assertEqual(first["first_attempts"]["attempts"], 2)
        self.assertEqual(first["first_attempts"]["estimated_cost"], "0.0071")
        self.assertEqual(first["rework"]["attempts"], 3)
        self.assertEqual(first["rework"]["retries"], 3)
        self.assertEqual(first["rework"]["totals"]["total_tokens"], 4800)
        self.assertEqual(first["rework"]["estimated_cost"], "0.01065")
        self.assertEqual(
            [(r["step"], r["attempt"]) for r in first["details"]],
            [
                ("s1", 1),
                ("s1", 2),
                ("s2", 1),
                ("s1", 3),
                ("s2", 2),
            ],
        )
        self.assertEqual(second["rework"]["attempts"], 0)
        self.assertEqual(second["subtotal"]["estimated_cost"], "0.00355")

        self.assertEqual(data["shared_reviews"]["subtotal"]["estimated_cost"], "0.0071")
        self.assertEqual(data["shared_reviews"]["additional"]["estimated_cost"], "0.00355")
        self.assertEqual(data["shared_reviews"]["details"][1]["origin"], "client-reported")
        self.assertEqual(data["rework"]["estimated_cost"], "0.01065")
        self.assertEqual(data["total"]["attempts"], 8)
        self.assertEqual(data["total"]["retries"], 3)
        self.assertEqual(data["total"]["totals"]["reasoning_output_tokens"], 240)
        self.assertEqual(data["total"]["totals"]["total_tokens"], 12800)
        self.assertEqual(data["total"]["estimated_cost"], "0.0284")
        self.assertNotIn("texto privado", json.dumps(data))

    def test_partial_usage_and_cache_distinguish_observed_values_from_totals(self):
        no_cache = {"input_tokens": 700, "output_tokens": 100}
        current = batch(
            estoque={
                "history": [{"id": "s1", **attempt("blocked")}],
                "steps": {"s1": attempt("passed", no_cache)},
            },
        )
        data = costs.summary(current, [review("candidate", "running", None)], rates=RATES)
        task = data["tasks"][0]
        self.assertEqual(task["subtotal"]["coverage"], "complete")
        self.assertEqual(task["subtotal"]["totals"]["total_tokens"], 2400)
        self.assertIsNone(task["subtotal"]["totals"]["cached_input_tokens"])
        self.assertIsNone(task["rework"]["estimated_cost"])
        self.assertIsNone(task["rework"]["observed_cost"])
        self.assertEqual(data["total"]["coverage"], "partial")
        self.assertEqual(data["total"]["measured_attempts"], 2)
        self.assertEqual(data["total"]["priced_attempts"], 1)
        self.assertIsNone(data["total"]["totals"]["total_tokens"])
        self.assertEqual(data["total"]["observed_tokens"], 2400)
        self.assertEqual(data["total"]["observed"]["cached_input_tokens"], 300)
        self.assertIsNone(data["total"]["estimated_cost"])
        self.assertEqual(data["total"]["observed_cost"], "0.00355")
        self.assertNotIn("details", task)
        self.assertNotIn("details", data["shared_reviews"])

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            costs.human(data)
        self.assertIn("tokens totais indisponível", out.getvalue())
        self.assertIn("tokens observados 2400", out.getvalue())
        self.assertIn("custo observado 0.00355 em 1/3 tentativas", out.getvalue())

    def test_pending_replacement_does_not_count_as_attempt(self):
        current = batch(
            estoque={
                "history": [{"id": "s1", **attempt("running", None), "ticket": "ticket privado"}],
                "steps": {"s1": {"status": "pending"}, "s2": {"status": "pending"}},
            },
        )
        data = costs.summary(current, [], details=True)
        task = data["tasks"][0]
        self.assertEqual(task["subtotal"]["attempts"], 1)
        self.assertEqual(task["details"][0]["status"], "interrupted")
        self.assertEqual(task["rework"]["attempts"], 0)
        self.assertEqual(data["total"]["coverage"], "unavailable")
        self.assertNotIn("ticket", json.dumps(data))

    def test_zero_cost_is_known_and_rates_are_validated_without_usage(self):
        zero = {field: 0 for field in COUNTS}
        measured = costs.summary(batch(), [review("candidate", counts=zero)], rates=RATES)["total"]
        self.assertEqual(measured["estimated_cost"], "0.0")
        self.assertEqual(measured["observed_tokens"], 0)
        self.assertIsNone(costs.summary(batch(), [review("candidate")])["total"]["estimated_cost"])
        with self.assertRaises(ValueError):
            costs.summary(batch(), [], rates=["2", "NaN", "4"])
        with self.assertRaises(ValueError):
            costs.summary(batch(), [], rates=["2", "4"])
