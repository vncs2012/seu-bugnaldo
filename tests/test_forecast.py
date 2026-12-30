import json
import unittest
from copy import deepcopy

from bugnaldo import planning, policy
from bugnaldo.forecast import predict
from tests.test_planning import team


def observation(**overrides):
    return {
        "agent": "private-agent",
        "role": "dev",
        "model": "approved-model",
        "risk": "normal",
        "passed": 6,
        "failed": 1,
        "reworked": 1,
        "measured": 8,
        "tokens": 801,
        "measured_sources": 8,
        "p80": 119,
        **overrides,
    }


class ForecastTests(unittest.TestCase):
    def setUp(self):
        self.plan = {
            "steps": [{"role": "dev"}],
            "agents": {"dev": {"name": "private-agent"}},
            "risk": "normal",
            "task": "private-task",
        }
        self.choices = [{"role": "dev", "model": "approved-model", "reserve": 100}]

    def test_mean_percentile_and_rounded_retry_are_separate(self):
        result = predict(self.plan, self.choices, [observation()], limit=148)
        self.assertEqual(
            result,
            {
                "expected_tokens": 101,
                "retry_tokens": 30,
                "suggested_budget": 149,
                "historical_steps": 1,
                "total_steps": 1,
                "exceeds_limit": True,
                "steps": [
                    {
                        "step": "s1",
                        "role": "dev",
                        "model": "approved-model",
                        "reserve": 100,
                        "source": "history",
                        "reason": "sufficient-history",
                        "measured_sources": 8,
                        "measured": 8,
                        "attempts": 8,
                        "p80": 119,
                        "expected_tokens": 101,
                        "retry_tokens": 30,
                        "suggested_budget": 149,
                    },
                ],
            },
        )
        self.assertFalse(predict(self.plan, self.choices, [observation()], limit=149)["exceeds_limit"])

    def test_prudent_reference_never_reduces_reserve_and_can_use_the_mean(self):
        for tokens, p80, reference in [(400, 70, 100), (808, 90, 101)]:
            with self.subTest(reference=reference):
                row = observation(passed=8, failed=0, reworked=0, tokens=tokens, p80=p80)
                result = predict(self.plan, self.choices, [row])
                self.assertEqual(result["expected_tokens"], tokens // 8)
                self.assertEqual(result["retry_tokens"], 0)
                self.assertEqual(result["suggested_budget"], reference)

    def test_all_failures_and_rework_provision_at_most_one_retry(self):
        row = observation(passed=0, failed=5, reworked=3)
        result = predict(self.plan, self.choices, [row])
        self.assertEqual(result["retry_tokens"], 119)
        self.assertEqual(result["suggested_budget"], 238)

    def test_matching_requires_agent_role_model_and_risk(self):
        history = [
            observation(agent="other-agent"),
            observation(role="qa"),
            observation(model="expensive-model"),
            observation(risk="high"),
        ]
        result = predict(self.plan, self.choices, history)
        self.assertEqual(result["steps"][0]["model"], "approved-model")
        self.assertEqual(result["steps"][0]["reason"], "no-history")
        self.assertEqual(result["suggested_budget"], 100)
        self.assertEqual(result["historical_steps"], 0)

    def test_thresholds_include_exactly_eight_sources_and_75_percent_coverage(self):
        row = observation(passed=14, measured=12)
        for overrides, source, reason in [
            ({}, "history", "sufficient-history"),
            ({"measured_sources": 7}, "catalog", "insufficient-sources"),
            ({"measured": 11}, "catalog", "low-coverage"),
        ]:
            with self.subTest(overrides=overrides):
                result = predict(self.plan, self.choices, [row | overrides])
                step = result["steps"][0]
                self.assertEqual(step["source"], source)
                self.assertEqual(step["reason"], reason)
                self.assertEqual(step["attempts"], 16)
                if source == "catalog":
                    self.assertEqual(result["suggested_budget"], 100)
                    self.assertEqual(result["retry_tokens"], 0)

    def test_legacy_and_missing_percentile_use_the_reserve(self):
        row = observation()
        for missing in [("measured_sources", "p80"), ("p80",)]:
            with self.subTest(missing=missing):
                history = [{key: value for key, value in row.items() if key not in missing}]
                result = predict(self.plan, self.choices, history)
                step = result["steps"][0]
                self.assertEqual(step["reason"], "incomplete-history")
                self.assertEqual(step["measured"], 8)
                self.assertEqual(step["attempts"], 8)
                self.assertIsNone(step["p80"])
                self.assertEqual(result["expected_tokens"], 100)
                self.assertEqual(result["retry_tokens"], 0)

    def test_duplicate_aggregates_do_not_inflate_source_counts(self):
        duplicates = [observation(), observation(measured_sources=7)]
        for history in (duplicates, duplicates[::-1], [duplicates[0]] * 2):
            with self.subTest(history=history):
                result = predict(self.plan, self.choices, history)
                self.assertEqual(result["steps"][0]["reason"], "duplicate-history")
                self.assertEqual(result["suggested_budget"], 100)

    def test_invalid_telemetry_uses_the_reserve(self):
        for values in [
            {"passed": None},
            {"failed": True},
            {"reworked": -1},
            {"measured": 9},
            {"measured_sources": 9},
            {"tokens": -1},
            {"p80": 1000},
            {"p80": 1.5},
            {"measured": 0},
        ]:
            with self.subTest(values=values):
                result = predict(self.plan, self.choices, [observation(**values)])
                self.assertEqual(result["steps"][0]["reason"], "invalid-history")
                self.assertEqual(result["suggested_budget"], 100)

    def test_zero_measurements_and_zero_token_usage_are_distinct(self):
        unmeasured = observation(
            passed=0, failed=0, reworked=0, measured=0, tokens=0, measured_sources=0, p80=0
        )
        unmeasured_result = predict(self.plan, self.choices, [unmeasured])
        self.assertEqual(unmeasured_result["steps"][0]["reason"], "insufficient-sources")
        self.assertEqual(unmeasured_result["suggested_budget"], 100)

        measured = observation(tokens=0, p80=0)
        measured_result = predict(self.plan, self.choices, [measured])
        self.assertEqual(measured_result["steps"][0]["source"], "history")
        self.assertEqual(measured_result["expected_tokens"], 0)
        self.assertEqual(measured_result["suggested_budget"], 125)

    def test_qa_preparation_and_validation_each_get_a_budget(self):
        scenario = planning.plan(team(), "Ajustar permissão no cadastro", [])
        config = {
            "models": [
                {"id": "qa-model", "tier": 3, "reserve": 110, "roles": ["verificadora"]},
                {
                    "id": "general-model",
                    "tier": 3,
                    "reserve": 100,
                    "roles": ["implementador", "testadora", "revisora"],
                },
            ],
        }
        choices = policy.preview(config, scenario)["routing"]
        history = [
            observation(
                agent="verificadora",
                role="verificadora",
                model="qa-model",
                risk="high",
                tokens=961,
                p80=151,
            ),
        ]
        result = predict(scenario, choices, history)
        self.assertEqual([step["step"] for step in result["steps"]], ["s1", "s2", "s3", "s4", "s5"])
        qa_steps = [step for step in result["steps"] if step["source"] == "history"]
        self.assertEqual([step["step"] for step in qa_steps], ["s1", "s4"])
        self.assertEqual([step["model"] for step in qa_steps], ["qa-model", "qa-model"])
        self.assertEqual(result["expected_tokens"], 542)
        self.assertEqual(result["retry_tokens"], 76)
        self.assertEqual(result["suggested_budget"], 678)
        self.assertEqual(result["historical_steps"], 2)
        self.assertEqual(result["total_steps"], 5)

    def test_fixed_route_without_model_and_empty_plan(self):
        choices = [{"role": "dev", "reserve": 125}]
        result = predict(self.plan, choices, [observation()])
        self.assertEqual(result["steps"][0]["reason"], "no-model")
        self.assertIsNone(result["steps"][0]["model"])
        self.assertEqual(result["suggested_budget"], 125)
        empty = predict({"steps": []}, [], None)
        self.assertEqual(empty["steps"], [])
        self.assertEqual(empty["total_steps"], 0)
        self.assertEqual(empty["suggested_budget"], 0)
        self.assertFalse(empty["exceeds_limit"])

    def test_limit_and_totals_remain_exact_above_float_precision(self):
        limit = 2**63 - 1
        choices = [self.choices[0] | {"reserve": limit}]
        result = predict(self.plan, choices, [observation(tokens=8 * limit + 1, p80=limit)], limit=limit)
        self.assertEqual(result["expected_tokens"], limit + 1)
        self.assertEqual(result["retry_tokens"], 2**61)
        self.assertEqual(result["suggested_budget"], 2**63 + 2**61)
        self.assertTrue(result["exceeds_limit"])
        for invalid_limit in (0, -1, True, limit + 1, 1.25):
            with self.subTest(limit=invalid_limit), self.assertRaises(ValueError):
                predict(self.plan, choices, [], limit=invalid_limit)

    def test_invalid_choices_do_not_drop_any_steps_or_change_reserve(self):
        for choices in ([], [{}], self.choices * 2, [self.choices[0] | {"reserve": True}]):
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                predict(self.plan, choices, [])

    def test_result_and_inputs_do_not_share_history_or_task_content(self):
        history = [observation(internal_note="private-history")]
        inputs = (self.plan, self.choices, history)
        snapshot = deepcopy(inputs)
        result = predict(*inputs)
        self.assertEqual(inputs, snapshot)
        self.assertEqual(predict(*inputs), result)
        report = json.dumps(result)
        for private in ["private-agent", "private-task", "private-history"]:
            self.assertNotIn(private, report)
