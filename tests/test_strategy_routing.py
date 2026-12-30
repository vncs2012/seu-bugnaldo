"""Seleção por preferência dentro dos limites de roteamento."""

import unittest

from bugnaldo.routing import choose
from tests.test_routing import model, record


def route(models, preference, *, risk="low", history=(), remaining=None, retry=False, previous=None):
    return choose(
        models,
        role="dev",
        risk=risk,
        agent="dev-a",
        retry=retry,
        history=history,
        remaining=remaining,
        previous=previous,
        preference=preference,
    )


class StrategyRoutingTests(unittest.TestCase):
    def test_economic_compares_worst_case_price_across_tiers_with_stable_ties(self):
        models = [
            model("entry", 1, 100, rates=["1", "0", "5"]),
            model("higher", 3, 200, rates=["1", "0", "2"]),
            model("middle-z", 2, 400, rates=["1", "0", "1"]),
            model("middle-a", 2, 200, rates=["1", "0", "2"]),
        ]
        expected = {
            "model": "middle-a",
            "tier": 2,
            "reserve": 200,
            "reason": "preference_economic",
            "samples": 0,
        }
        self.assertEqual(route(models, "economic"), expected)
        self.assertEqual(route(list(reversed(models)), "economic"), expected)
        self.assertEqual(route(models[:2], "economic")["model"], "higher")

    def test_economic_missing_price_switches_all_affordable_tiers_to_reserve(self):
        models = [
            model("small-reserve", 1, 100, rates=["1", "0", "5"]),
            model("small-bill", 2, 200, rates=["1", "0", "2"]),
            model("unknown", 3, 300),
        ]
        self.assertEqual(route(models, "economic")["model"], "small-reserve")
        self.assertEqual(route(models, "economic", remaining=200)["model"], "small-bill")

    def test_quality_uses_highest_affordable_tier_and_conservative_price_within_it(self):
        models = [
            model("entry", 1, 50),
            model("middle", 2, 90),
            model("expert-small", 3, 100, rates=["1", "0", "5"]),
            model("expert-priced", 3, 200, rates=["1", "0", "2"]),
            model("expert-review", 3, 1, roles=("reviewer",)),
        ]
        result = route(models, "quality")
        self.assertEqual(result["model"], "expert-priced")
        self.assertEqual(result["reason"], "preference_quality")
        self.assertEqual(route(models, "quality", remaining=90)["model"], "middle")
        self.assertEqual(route(models, "quality", remaining=100)["model"], "expert-small")
        self.assertEqual(
            route(models + [model("expert-unknown", 3, 150)], "quality")["model"], "expert-small"
        )
        for preference in ("economic", "quality"):
            with self.subTest(preference=preference):
                with self.assertRaisesRegex(ValueError, "saldo de tokens"):
                    route(models, preference, risk="high", remaining=99)

    def test_history_avoids_proven_failures_and_reports_the_preferred_baseline(self):
        models = [model("entry", 1, 100), model("middle", 2, 200), model("expert", 3, 300)]
        history = [record("entry", passed=1, failed=7), record("expert", passed=2, reworked=8)]
        for preference, baseline in (
            ("economic", {"model": "entry", "samples": 8, "passed": 1}),
            ("quality", {"model": "expert", "samples": 10, "passed": 2}),
        ):
            with self.subTest(preference=preference):
                result = route(models, preference, history=history)
                self.assertEqual(result["model"], "middle")
                self.assertEqual(result["reason"], "history_avoid")
                self.assertEqual(result["baseline"], baseline)

    def test_proven_quality_can_override_the_cost_ranking(self):
        models = [model("entry", 1, 100), model("expert", 3, 300)]
        history = [record("entry", passed=80, failed=20), record("expert", passed=100)]
        result = route(models, "economic", history=history)
        self.assertEqual(result["model"], "expert")
        self.assertEqual(result["reason"], "history_quality")
        self.assertEqual(result["baseline"], {"model": "entry", "samples": 100, "passed": 80})

    def test_history_consumption_requires_equal_or_better_quality_in_the_same_tier(self):
        models = [model("base", 2, 100), model("efficient", 2, 120), model("entry", 1, 140)]
        base = record("base", passed=10, measured=10, tokens=1000)
        low_usage_in_other_tier = record("entry", passed=10, measured=10, tokens=100)
        for preference in ("economic", "quality"):
            with self.subTest(preference=preference):
                history = [
                    base,
                    low_usage_in_other_tier,
                    record("efficient", passed=10, measured=10, tokens=800),
                ]
                result = route(models, preference, history=history)
                self.assertEqual(result["model"], "efficient")
                self.assertEqual(result["reason"], "history_consumption")
                self.assertEqual(result["baseline"], {"model": "base", "samples": 10, "passed": 10})
                history[-1] = record("efficient", passed=9, reworked=1, measured=10, tokens=500)
                result = route(models, preference, history=history)
                self.assertEqual(result["model"], "base")
                self.assertEqual(result["reason"], f"preference_{preference}")

    def test_retries_respect_previous_tier_and_skip_a_proven_bad_upgrade(self):
        models = [model("entry", 1, 100), model("middle", 2, 200), model("expert", 3, 300)]
        for preference in ("economic", "quality"):
            with self.subTest(preference=preference):
                history = [record("expert", failed=10)]
                result = route(models, preference, history=history, retry=True, previous="middle")
                self.assertEqual(
                    result,
                    {"model": "middle", "tier": 2, "reserve": 200, "reason": "retry_available", "samples": 0},
                )
                result = route(models, preference, history=history, retry=True, previous="expert")
                self.assertEqual(result["model"], "expert")
                self.assertEqual(result["reason"], "retry_available")
                result = route(models, preference, retry=True, previous="middle", remaining=199)
                self.assertEqual(result["model"], "entry")
                self.assertEqual(result["reason"], "retry_available")
                result = route(models, preference, retry=True, previous="middle", remaining=300)
                self.assertEqual(result["model"], "expert")
                self.assertEqual(result["reason"], "retry_escalation")

    def test_unknown_preference_raises_value_error(self):
        for preference in ("cheap", None, []):
            with self.subTest(preference=preference):
                with self.assertRaisesRegex(ValueError, "Preferência inválida"):
                    route([model("entry", 1, 100)], preference)
