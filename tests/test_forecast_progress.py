import unittest
from copy import deepcopy

from bugnaldo import budget, orchestration
from bugnaldo.forecast_progress import progress


def attempt(status, reserve=None, **usage):
    metrics = {}
    if reserve is not None:
        metrics["reserve"] = reserve
    if usage:
        metrics["usage"] = usage
    return {"status": status, "metrics": metrics}


def run_state(*attempts, history=()):
    return {
        "steps": {f"s{index}": row for index, row in enumerate(attempts, 1)},
        "history": list(history),
    }


def prediction(*reserves):
    rows = [
        {
            "step": f"s{index}",
            "role": "tester",
            "model": "modelo-de-teste",
            "reserve": reserve,
            "expected_tokens": reserve,
            "retry_tokens": 5,
            "suggested_budget": reserve + 5,
        }
        for index, reserve in enumerate(reserves, 1)
    ]
    return {
        "expected_tokens": sum(reserves),
        "retry_tokens": 5 * len(rows),
        "suggested_budget": sum(row["suggested_budget"] for row in rows),
        "historical_steps": 0,
        "total_steps": len(rows),
        "exceeds_limit": False,
        "steps": rows,
    }


class ForecastProgressTest(unittest.TestCase):
    def test_failed_and_blocked_steps_only_return_after_retry(self):
        run = run_state(
            attempt("passed", 60, input_tokens=25, output_tokens=5),
            attempt("failed", 30, input_tokens=8, output_tokens=2),
            attempt("blocked", 20, input_tokens=5),
            attempt("pending"),
        )
        estimate = prediction(60, 30, 20, 10)
        before = progress(run, estimate, budget.summary(run, None))
        self.assertEqual(before["pending_tokens"], 15)
        self.assertEqual(before["projected_tokens"], 75)
        self.assertIsNone(before["actual_tokens"])
        self.assertIsNone(before["projected_shortfall"])

        orchestration.retry(run, "s2", stopped=False)
        after = progress(run, estimate, budget.summary(run, None))
        self.assertEqual(after["pending_tokens"], 50)
        self.assertEqual(after["projected_tokens"], 110)

        run["steps"]["s2"] = attempt("running", 40)
        resumed = progress(run, estimate, budget.summary(run, None))
        self.assertEqual(resumed["pending_tokens"], 15)
        self.assertEqual(resumed["projected_tokens"], 115)

    def test_status_view_counts_parallel_reservations_once_and_reports_shortfall(self):
        run = run_state(
            attempt("running", 40),
            attempt("running", 20),
            attempt("pending"),
        )
        view = {
            "status": "active",
            "ready": [],
            "steps": [{"id": key, "status": row["status"]} for key, row in run["steps"].items()],
        }
        estimate = prediction(50, 50, 30)
        balance = budget.summary(run, 85)
        inputs = deepcopy((view, estimate, balance))
        self.assertEqual(
            progress(view, estimate, balance),
            {
                "projected_tokens": 95,
                "pending_tokens": 35,
                "projected_shortfall": 10,
                "actual_tokens": None,
                "delta_tokens": None,
                "budget_delta": None,
            },
        )
        self.assertEqual((view, estimate, balance), inputs)

    def test_partial_telemetry_in_current_or_previous_attempt_hides_actual(self):
        complete = attempt("passed", 30, input_tokens=8, output_tokens=2)
        partial = attempt("passed", 30, input_tokens=2)
        previous = {"id": "s1", **attempt("failed", 20, output_tokens=2)}
        estimate = prediction(30)
        for run, projected in (
            (run_state(partial), 30),
            (run_state(complete, history=[previous]), 30),
        ):
            with self.subTest(run=run):
                result = progress(run, estimate, budget.summary(run, 35))
                self.assertEqual(result["projected_tokens"], projected)
                self.assertEqual(result["projected_shortfall"], 0)
                self.assertIsNone(result["actual_tokens"])
                self.assertIsNone(result["delta_tokens"])
                self.assertIsNone(result["budget_delta"])

    def test_measured_total_includes_rework_and_overrun(self):
        run = run_state(
            attempt("passed", 30, input_tokens=40, output_tokens=15),
            history=[{"id": "s1", **attempt("failed", 20, input_tokens=10, output_tokens=5)}],
        )
        self.assertEqual(
            progress(run, prediction(30), budget.summary(run, 60)),
            {
                "projected_tokens": 70,
                "pending_tokens": 0,
                "projected_shortfall": 10,
                "actual_tokens": 70,
                "delta_tokens": 40,
                "budget_delta": 35,
            },
        )

    def test_zero_actual_is_a_measured_total(self):
        run = run_state(attempt("passed", input_tokens=0, output_tokens=0))
        result = progress(run, prediction(30), budget.summary(run, None))
        self.assertEqual(result["actual_tokens"], 0)
        self.assertEqual(result["delta_tokens"], -30)
        self.assertEqual(result["budget_delta"], -35)
