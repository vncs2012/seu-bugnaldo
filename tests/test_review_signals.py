from __future__ import annotations

import unittest

from bugnaldo.review_signals import signals


def report(*, base_status="passed", candidate_status="passed", delta=None, diff_status="unchanged"):
    before = {"total": 10, "passed": 10, "failed": 0, "skipped": 0}
    after = dict(before)
    if delta:
        after = {key: before[key] + value for key, value in delta.items()}
    diff = {
        "status": diff_status,
        "commands": [
            {"status": diff_status, "counts": delta or {"total": 0, "passed": 0, "failed": 0, "skipped": 0}}
        ],
        "counts": {key: (delta or {}).get(key, 0) for key in before},
    }
    return {
        "status": "failed" if candidate_status == "failed" else "passed",
        "base": {
            "status": base_status,
            "commands": [{"status": base_status, "counts": before}],
            "counts": before,
        },
        "candidate": {
            "status": candidate_status,
            "commands": [{"status": candidate_status, "counts": after}],
            "counts": after,
        },
        "differences": diff,
    }


def plan(**updates):
    value = {"depth": "focused", "coverage_complete": True, "scope_gaps": 0, "checks_reusable": True}
    value.update(updates)
    return value


class ReviewSignalsTests(unittest.TestCase):
    def test_unchanged_skips_are_not_complete_evidence(self):
        checks = report()
        for side in ("base", "candidate"):
            checks[side]["counts"].update(passed=9, skipped=1)
        result = signals(checks, plan(), "balanced")
        self.assertFalse(result["reuse"])
        self.assertIn("checks_skipped", result["reasons"])

    def test_clean_evidence_respects_mode_and_allows_reuse(self):
        result = signals(report(), plan(), "economic")
        self.assertEqual(result, {"depth": "focused", "reuse": True, "reasons": [], "action": "review"})
        self.assertEqual(signals(report(), plan(), "balanced")["depth"], "standard")
        self.assertEqual(signals(report(), plan(), "rigorous")["depth"], "deep")

    def test_count_regression_requires_rework_and_deep_review(self):
        result = signals(report(delta={"failed": 1, "passed": -1}, diff_status="changed"), plan(), "economic")
        self.assertEqual(result["depth"], "deep")
        self.assertFalse(result["reuse"])
        self.assertIn("test_regression", result["reasons"])
        self.assertEqual(result["action"], "rework")

    def test_missing_or_malformed_evidence_is_investigated(self):
        missing = signals(None, plan(), "balanced")
        self.assertEqual(missing["action"], "investigate")
        self.assertIn("checks_missing", missing["reasons"])
        invalid = signals({"status": "passed"}, plan(), "balanced")
        self.assertIn("base_invalid", invalid["reasons"])
        self.assertIn("check_evidence_incomplete", invalid["reasons"])
        self.assertEqual(invalid["action"], "investigate")

    def test_candidate_failure_requires_rework(self):
        result = signals(report(candidate_status="failed"), plan(), "balanced")
        self.assertIn("candidate_failed", result["reasons"])
        self.assertEqual(result["action"], "rework")
        self.assertFalse(result["reuse"])

    def test_invalid_baseline_and_uncovered_changes_are_deep_investigation(self):
        result = signals(
            report(base_status="error"),
            plan(coverage_complete=False, scope_gaps=2),
            "economic",
        )
        self.assertEqual(result["depth"], "deep")
        self.assertEqual(result["action"], "investigate")
        self.assertIn("base_invalid", result["reasons"])
        self.assertIn("uncovered_changes", result["reasons"])
        self.assertFalse(result["reuse"])

    def test_deteriorating_skip_or_total_counts_trigger_investigation(self):
        result = signals(
            report(delta={"total": -1, "passed": -1, "skipped": 1}, diff_status="changed"),
            plan(),
            "balanced",
        )
        self.assertEqual(result["action"], "investigate")
        self.assertTrue(
            {"pass_count_down", "test_coverage_down", "skip_count_up"}.issubset(result["reasons"])
        )

    def test_review_depth_can_increase_mode_depth_without_approval_output(self):
        result = signals(report(), plan(depth="deep"), "economic")
        self.assertEqual(result["depth"], "deep")
        self.assertNotIn("approved", result)


if __name__ == "__main__":
    unittest.main()
