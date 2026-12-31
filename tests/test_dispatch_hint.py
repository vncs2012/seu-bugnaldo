"""Compact coordinator decisions for fast-flow results."""

import json
import unittest

from bugnaldo.dispatch_hint import hint


def reservation(*, access="scoped-edit"):
    return {
        "ticket": "private-ticket-value",
        "packet": {
            "id": "private-step-value",
            "role": "private-role-value",
            "revision": "private-revision-value",
            "code_access": access,
            "scope": ["private-file-value.py"],
            "context": {
                "code_access": access,
                "acceptance": ["private-criterion-value"],
                "objective": "private-summary-value",
            },
        },
    }


class DispatchHintTests(unittest.TestCase):
    def test_valid_reservation_precedes_post_reservation_wait(self):
        data = {
            "reservation": reservation(),
            "next": {"action": "wait", "status": "active"},
        }

        result = hint(data, "balanced")

        self.assertEqual(result["action"], "delegate")
        self.assertEqual(result["access"], "packet_only")
        self.assertEqual(result["criteria"], "preserve")
        self.assertNotIn("ticket", result)
        for private_value in (
            "private-ticket-value",
            "private-step-value",
            "private-role-value",
            "private-file-value.py",
            "private-criterion-value",
            "private-summary-value",
            "private-revision-value",
        ):
            self.assertNotIn(private_value, json.dumps(result))

    def test_invalid_reservation_does_not_override_wait(self):
        result = hint(
            {"reservation": {"ticket": "ticket-without-packet"}, "next": {"action": "wait"}},
            "economic",
        )

        self.assertEqual(result["action"], "wait")

    def test_dispatch_review_wait_and_stops_are_distinct(self):
        cases = (
            ({"next": {"action": "dispatch"}}, "reserve"),
            ({"next": {"action": "review"}}, "review"),
            ({"next": {"action": "batch_review"}}, "review"),
            ({"next": {"action": "wait"}}, "wait"),
            ({"next": {"action": "failure"}}, "stop"),
            ({"next": {"action": "budget"}}, "stop"),
            ({"next": {"action": "stale"}}, "stop"),
            ({"next": {"status": "halted"}}, "stop"),
            ({"reservation_error": "private reservation detail", "next": {"action": "dispatch"}}, "stop"),
        )
        for data, expected in cases:
            with self.subTest(data=data):
                self.assertEqual(hint(data, "balanced")["action"], expected)
        self.assertEqual(
            hint({"reservation": reservation(), "next": {"action": "failure"}}, "balanced")["action"],
            "stop",
        )

    def test_malformed_access_is_not_a_valid_reservation(self):
        packet = reservation()
        packet["packet"]["code_access"] = ["scoped-edit"]
        self.assertEqual(
            hint({"reservation": packet, "next": {"action": "wait"}}, "balanced")["action"],
            "wait",
        )

    def test_review_guidance_is_constrained_and_mode_adjusts_depth(self):
        economic = hint({"next": {"action": "review"}}, "economic")
        rigorous = hint({"next": {"action": "review"}}, "rigorous")

        self.assertEqual(economic["review"]["tests"], "counts_only")
        self.assertEqual(economic["review"]["diff"], "summary_only")
        self.assertEqual(economic["review"]["reuse"], "same_revision_only")
        self.assertEqual(economic["review"]["anomalies"], "inspect")
        self.assertEqual(economic["review"]["qa"], "independent")
        self.assertFalse(economic["review"]["approve"])
        self.assertEqual(economic["review"]["depth"], "targeted")
        self.assertEqual(rigorous["review"]["depth"], "deep")
        self.assertFalse(rigorous["review"]["approve"])

    def test_resume_signal_does_not_expose_instance_or_ticket(self):
        claim = reservation(access="read-only")
        claim["resume_instance"] = "private-qa-instance"
        decision = hint({"reservation": claim, "next": {"action": "wait"}}, "balanced")
        self.assertTrue(decision["resume"])
        self.assertEqual(decision["action"], "delegate")
        self.assertNotIn("private-", json.dumps(decision))
        claim["packet"]["code_access"] = claim["packet"]["context"]["code_access"] = "scoped-edit"
        decision = hint({"reservation": claim, "next": {"action": "wait"}}, "balanced")
        self.assertNotIn("resume", decision)

    def test_unknown_mode_or_malformed_result_stops_without_echoing_input(self):
        self.assertEqual(hint(None, "balanced"), {"action": "stop", "reason": "invalid_input"})
        self.assertEqual(hint({"private": "do not copy"}, "unknown")["action"], "stop")
        self.assertEqual(hint({}, []), {"action": "stop", "reason": "invalid_input"})


if __name__ == "__main__":
    unittest.main()
