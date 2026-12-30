"""Escolha de modelo condicionada por risco, papel, saldo e evidência local."""

import unittest

from bugnaldo.routing import choose


def model(identifier, tier, reserve, *, roles=(), rates=None):
    candidate = {"id": identifier, "tier": tier, "reserve": reserve, "roles": list(roles)}
    if rates is not None:
        candidate["rates"] = rates
    return candidate


def record(
    identifier, *, passed=0, failed=0, reworked=0, measured=0, tokens=0, agent="dev-a", role="dev", risk="low"
):
    return {
        "agent": agent,
        "role": role,
        "risk": risk,
        "model": identifier,
        "passed": passed,
        "failed": failed,
        "reworked": reworked,
        "measured": measured,
        "tokens": tokens,
    }


def route(models, *, role="dev", risk="low", retry=False, history=(), remaining=None):
    return choose(
        models, role=role, risk=risk, agent="dev-a", retry=retry, history=history, remaining=remaining
    )


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.models = [model("entry", 1, 100), model("medium", 2, 200), model("expert", 3, 300)]

    def test_risk_sets_a_tier_floor_and_role_must_be_explicitly_allowed(self):
        models = self.models + [model("review-only", 1, 1, roles=("reviewer",))]
        for risk, identifier in {"low": "entry", "normal": "medium", "high": "expert"}.items():
            with self.subTest(risk=risk):
                self.assertEqual(route(models, risk=risk)["model"], identifier)
        self.assertEqual(route(models, role="reviewer")["model"], "review-only")
        with self.assertRaisesRegex(ValueError, "papel e ao piso de risco"):
            route(models[:1], risk="high")
        with self.assertRaisesRegex(ValueError, "papel e ao piso de risco"):
            route(models[-1:])
        with self.assertRaisesRegex(ValueError, "Risco inválido"):
            route(models, risk="critical")

    def test_reserve_is_a_hard_limit_including_on_retries(self):
        self.assertEqual(route(self.models, risk="normal", remaining=200)["reserve"], 200)
        with self.assertRaisesRegex(ValueError, "saldo de tokens"):
            route(self.models, risk="normal", remaining=199)
        with self.assertRaisesRegex(ValueError, "saldo de tokens"):
            route(self.models, remaining=0)
        self.assertEqual(
            route(self.models, risk="normal", retry=True, remaining=299),
            {"model": "medium", "tier": 2, "reserve": 200, "reason": "retry_available", "samples": 0},
        )

    def test_retry_escalates_when_possible_and_keeps_a_single_eligible_model(self):
        self.assertEqual(
            route(self.models, retry=True),
            {"model": "medium", "tier": 2, "reserve": 200, "reason": "retry_escalation", "samples": 0},
        )
        self.assertEqual(route(self.models, risk="normal", retry=True)["model"], "expert")
        self.assertEqual(route(self.models, risk="high", retry=True)["reason"], "retry_available")
        self.assertEqual(route(self.models[:1], retry=True)["model"], "entry")

    def test_cold_start_uses_comparable_rates_and_stable_identifier_ties(self):
        models = [
            model("small-reserve", 1, 100, rates=["1", "0", "5"]),
            model("small-bill", 1, 200, rates=["1", "0.5", "2"]),
            model("alternative", 1, 200, rates=["1", "1", "2"]),
        ]
        self.assertEqual(route(models)["model"], "alternative")
        self.assertEqual(route(list(reversed(models)))["model"], "alternative")
        models.append(model("unknown-rates", 1, 150))
        self.assertEqual(route(models)["model"], "small-reserve")

    def test_ignores_small_samples_and_other_profiles_roles_and_risk(self):
        history = [
            record("entry", failed=7),
            record("entry", failed=50, agent="dev-b"),
            record("entry", failed=50, role="tester"),
            record("entry", failed=50, risk="normal"),
            record("retired", passed=100),
            record("medium", passed=100),
        ]
        self.assertEqual(
            route(self.models, history=history),
            {"model": "entry", "tier": 1, "reserve": 100, "reason": "economy", "samples": 7},
        )

    def test_repeated_failures_and_rework_deprioritize_an_economic_choice(self):
        history = [record("entry", failed=4), record("entry", passed=2, reworked=4)]
        self.assertEqual(route(self.models, history=history)["reason"], "history_avoid")
        self.assertEqual(route(self.models, history=history)["model"], "medium")
        self.assertEqual(route(self.models, history=history, retry=True)["model"], "expert")
        self.assertEqual(route(self.models, history=history, remaining=100)["samples"], 10)

    def test_model_with_demonstrably_better_quality_can_win(self):
        history = [record("entry", passed=80, failed=20), record("medium", passed=100)]
        self.assertEqual(
            route(self.models, history=history),
            {
                "model": "medium",
                "tier": 2,
                "reserve": 200,
                "reason": "history_quality",
                "samples": 100,
                "baseline": {"model": "entry", "passed": 80, "samples": 100},
            },
        )
        self.assertEqual(route(self.models, history=history, remaining=100)["model"], "entry")
        self.assertEqual(
            route(self.models, history=history[:1] + [record("medium", passed=9)])["model"], "entry"
        )

    def test_consumption_uses_measured_coverage_and_preserves_quality(self):
        models = [self.models[0], model("efficient", 1, 120)]
        baseline = record("entry", passed=10, measured=10, tokens=1000)
        for contender, selected in (
            (record("efficient", passed=10, measured=8, tokens=640), "efficient"),
            (record("efficient", passed=11, measured=8, tokens=640), "entry"),
            (record("efficient", passed=10, measured=8, tokens=641), "entry"),
            (record("efficient", passed=9, reworked=1, measured=10, tokens=600), "entry"),
        ):
            with self.subTest(contender=contender):
                result = route(models, history=[baseline, contender])
                self.assertEqual(result["model"], selected)
                self.assertEqual(
                    result["reason"], "history_consumption" if selected == "efficient" else "economy"
                )

    def test_free_rate_does_not_turn_equal_cost_into_historical_savings(self):
        models = [model("free", 1, 100, rates=["0", "0", "0"])]
        history = [record("free", passed=10, measured=10, tokens=1000)]
        self.assertEqual(route(models, history=history)["reason"], "economy")
