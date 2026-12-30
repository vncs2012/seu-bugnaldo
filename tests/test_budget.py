import unittest

from bugnaldo import budget


def attempt(status, reserve=None, **usage):
    metrics = {}
    if reserve is not None:
        metrics["reserve"] = reserve
    if usage:
        metrics["usage"] = usage
    return {"status": status, "metrics": metrics}


def state(*attempts, history=()):
    return {
        "type": "bugnaldo-run-v1",
        "steps": {f"s{index}": row for index, row in enumerate(attempts, 1)},
        "history": [{"id": "s1", **row} for row in history],
    }


class BudgetTest(unittest.TestCase):
    def test_pending_does_not_consume_budget(self):
        run = state(attempt("pending"))
        self.assertEqual(
            budget.summary(run, 100),
            {
                "limit": 100,
                "spent": 0,
                "reserved": 0,
                "remaining": 100,
                "overrun": 0,
                "unmeasured": 0,
                "unreserved": 0,
                "status": "available",
            },
        )
        self.assertEqual(budget.available(run, 100), 100)
        self.assertIsNone(budget.require(run, 100, 100))

    def test_input_and_output_already_include_cache_and_reasoning(self):
        run = state(
            attempt(
                "passed",
                300,
                input_tokens=100,
                cached_input_tokens=20,
                output_tokens=50,
                reasoning_output_tokens=10,
            ),
            history=[attempt("failed", 100, input_tokens=30, output_tokens=0)],
        )
        data = budget.summary(run, 200)
        self.assertEqual(data["spent"], 180)
        self.assertEqual(data["reserved"], 0)
        self.assertEqual(data["remaining"], 20)
        self.assertEqual(data["unmeasured"], 0)

    def test_parallel_reservations_and_incomplete_previous_attempts(self):
        run = state(
            attempt("running", 40),
            attempt("running", 15),
            attempt("blocked", 20, output_tokens=5),
            attempt("passed", 15),
            history=[attempt("running", 25), attempt("failed", 10, input_tokens=12)],
        )
        data = budget.summary(run, 150)
        self.assertEqual(data["spent"], 17)
        self.assertEqual(data["reserved"], 110)
        self.assertEqual(data["unmeasured"], 4)
        self.assertEqual(data["remaining"], 23)
        self.assertIsNone(budget.require(run, 150, 23))
        with self.assertRaisesRegex(ValueError, "excede o saldo de 23 tokens"):
            budget.require(run, 150, 24)

    def test_old_attempt_without_usage_or_reserve_blocks_new_spend(self):
        run = state(attempt("pending"), history=[attempt("running")])
        data = budget.summary(run, 100)
        self.assertEqual(data["spent"], 0)
        self.assertEqual(data["remaining"], 100)
        self.assertEqual(data["unmeasured"], 1)
        self.assertEqual(data["unreserved"], 1)
        self.assertEqual(data["status"], "unknown")
        with self.assertRaisesRegex(ValueError, "sem medição completa nem reserva"):
            budget.available(run, 100)
        with self.assertRaises(ValueError):
            budget.require(run, 100, 1)

    def test_partial_measurement_without_reserve_blocks_new_spend(self):
        run = state(attempt("passed", input_tokens=10, reasoning_output_tokens=3))
        data = budget.summary(run, 100)
        self.assertEqual(data["spent"], 10)
        self.assertEqual(data["status"], "unknown")

    def test_active_attempt_without_reserve_blocks_new_spend(self):
        run = state(attempt("running"), attempt("pending"))
        data = budget.summary(run, 100)
        self.assertEqual(data["unmeasured"], 0)
        self.assertEqual(data["unreserved"], 1)
        self.assertEqual(data["status"], "unknown")

    def test_unlimited_budget_keeps_showing_measurement_and_gaps(self):
        run = state(attempt("running", 20), history=[attempt("failed", input_tokens=10)])
        data = budget.summary(run, None)
        self.assertEqual(data["status"], "unlimited")
        self.assertEqual(data["spent"], 10)
        self.assertEqual(data["reserved"], 20)
        self.assertEqual(data["unmeasured"], 1)
        self.assertIsNone(data["remaining"])
        self.assertEqual(data["overrun"], 0)
        self.assertIsNone(budget.available(run, None))
        self.assertIsNone(budget.require(run, None, 100))

    def test_consumption_may_exceed_reservation_and_limit(self):
        run = state(attempt("passed", 60, input_tokens=70, output_tokens=31))
        data = budget.summary(run, 100)
        self.assertEqual(data["spent"], 101)
        self.assertEqual(data["remaining"], 0)
        self.assertEqual(data["overrun"], 1)
        self.assertEqual(data["status"], "overrun")
        with self.assertRaisesRegex(ValueError, "esgotado"):
            budget.require(run, 100, 1)

    def test_all_available_budget_can_be_reserved(self):
        run = state(attempt("running", 100))
        data = budget.summary(run, 100)
        self.assertEqual(data["remaining"], 0)
        self.assertEqual(data["overrun"], 0)
        self.assertEqual(data["status"], "exhausted")
        with self.assertRaisesRegex(ValueError, "esgotado"):
            budget.available(run, 100)

    def test_only_positive_integers_define_limits_and_reservations(self):
        run = state(attempt("pending"))
        for value in (False, True, 0, -1, 10.5, "10"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "limite positivo"):
                    budget.summary(run, value)
                with self.assertRaisesRegex(ValueError, "reserva positiva"):
                    budget.require(run, None, value)
                with self.assertRaisesRegex(ValueError, "Reserva de tokens inválida"):
                    budget.summary(state(attempt("running", value)), 100)
