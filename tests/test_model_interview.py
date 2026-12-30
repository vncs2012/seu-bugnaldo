"""Conversa de modelos com catálogo sintético e sem dependências externas."""

import unittest

from bugnaldo import model_interview as interview
from bugnaldo import policy


class ModelInterviewTests(unittest.TestCase):
    def setUp(self):
        self.catalog = policy.catalog(
            {
                "models": [
                    {"id": "leve", "tier": 1, "reserve": 500},
                    {"id": "forte", "tier": 3, "reserve": 1500, "roles": ["reviewer"]},
                ],
                "token_budget": 4000,
            }
        )

    def question(self, answers, *, catalog=None, signals=(), mode="balanced"):
        return interview.next_question(answers, catalog=catalog, signals=signals, mode=mode)

    def test_without_catalog_asks_authorized_ids_and_client_skips_policy(self):
        question = self.question({"business": "Equipe de exemplo."})
        self.assertEqual(question["key"], "models")
        self.assertIn("leve:1:500,forte:3:1500", question["question"])
        self.assertEqual(interview.KEYS, ("models", "preference", "budget", "confirm_models"))
        default = {"models": interview.validate("models", "Padrão.")}
        self.assertEqual(default["models"], "client")
        self.assertIsNone(self.question(default))
        self.assertIsNone(interview.build(default, None))

    def test_inline_catalog_is_normalized_and_contains_no_rates(self):
        answer = interview.validate("models", "Leve : 1 : 0500, forte:3:1500")
        self.assertEqual(answer, "Leve:1:500,forte:3:1500")
        self.assertEqual(interview.validate("models", answer), answer)
        catalog = interview.parse_models(answer)
        self.assertEqual(
            catalog["models"],
            [
                {"id": "Leve", "tier": 1, "reserve": 500, "roles": []},
                {"id": "forte", "tier": 3, "reserve": 1500, "roles": []},
            ],
        )
        question = self.question({"models": answer}, catalog=catalog)
        self.assertEqual(question["key"], "preference")

    def test_text_aliases_and_ranges(self):
        for key, raw, expected in (
            ("preference", " ECONÔMICO. ", "economic"),
            ("preference", "Equilíbrio", "balanced"),
            ("preference", "Qualidade", "quality"),
            ("preference", "padrão do cliente", "client"),
            ("budget", "Limite do catálogo", "catalog"),
            ("budget", "Sem limite", "unlimited"),
            ("budget", "00100", "100"),
            ("confirm_models", "Confirmo", "yes"),
            ("confirm_models", "Não", "no"),
        ):
            with self.subTest(key=key, raw=raw):
                self.assertEqual(interview.validate(key, raw), expected)
                self.assertEqual(interview.validate(key, expected), expected)
        for key, raw in (
            ("preference", "rigorous"),
            ("budget", "0"),
            ("budget", "-5"),
            ("budget", "9223372036854775808"),
            ("confirm_models", "talvez"),
            ("models", "forte:0:500"),
            ("models", "forte:4:1500"),
            ("models", "leve:1:500,leve:3:1500"),
            ("models", "leve:1:500,"),
        ):
            with self.subTest(key=key, raw=raw), self.assertRaises(ValueError):
                interview.validate(key, raw)

    def test_credential_input_fails_without_echoing_value(self):
        for key in interview.KEYS:
            with self.subTest(key=key), self.assertRaises(ValueError) as error:
                interview.validate(key, "token=credencial-ficticia")
            self.assertNotIn("credencial-ficticia", str(error.exception))

    def test_signals_precede_economic_mode_and_mode_is_a_separate_answer(self):
        self.assertEqual(self.question({}, catalog=self.catalog)["recommendation"]["value"], "balanced")
        self.assertEqual(
            self.question({}, catalog=self.catalog, mode="economic")["recommendation"]["value"], "economic"
        )
        question = self.question(
            {"mode": "economic"}, catalog=self.catalog, mode="economic", signals=["pagamentos"]
        )
        self.assertEqual(question["key"], "preference")
        self.assertEqual(question["recommendation"]["value"], "quality")
        self.assertIsNone(self.question({"preference": "client"}, catalog=self.catalog))

    def test_budget_catalog_option_requires_a_catalog_limit(self):
        answers = {"preference": "economic"}
        question = self.question(answers, catalog=self.catalog)
        self.assertEqual(question["key"], "budget")
        self.assertEqual([option["value"] for option in question["options"]], ["catalog", "unlimited"])
        without_limit = {"models": self.catalog["models"]}
        self.assertEqual(
            [option["value"] for option in self.question(answers, catalog=without_limit)["options"]],
            ["unlimited"],
        )

        answers["budget"] = "catalog"
        self.assertEqual(self.question(answers, catalog=without_limit)["key"], "budget")
        self.assertIsNone(interview.preview(answers, without_limit))
        self.assertIsNone(interview.build(dict(answers, confirm_models="yes"), without_limit))

    def test_preview_is_available_before_confirming_and_build_requires_acceptance(self):
        answers = {"preference": "balanced", "budget": "catalog"}
        question = self.question(answers, catalog=self.catalog)
        self.assertEqual(question["key"], "confirm_models")
        self.assertEqual([option["value"] for option in question["options"]], ["yes", "no"])
        preview = interview.preview(answers, self.catalog)
        self.assertEqual(preview, dict(self.catalog, preference="balanced"))
        self.assertIsNone(interview.build(answers, self.catalog))
        rejected = dict(answers, confirm_models="no")
        self.assertIsNone(self.question(rejected, catalog=self.catalog))
        self.assertIsNone(interview.build(rejected, self.catalog))
        accepted = dict(answers, confirm_models="yes")
        self.assertIsNone(self.question(accepted, catalog=self.catalog))
        self.assertEqual(interview.build(accepted, self.catalog), preview)
        preview["models"][1]["roles"].clear()
        self.assertEqual(self.catalog["models"][1]["roles"], ["reviewer"])

    def test_unlimited_can_override_catalog_limit_or_set_another_limit(self):
        answers = {"preference": "quality", "confirm_models": "yes"}
        self.assertIsNone(interview.build(answers, self.catalog))
        self.assertNotIn("token_budget", interview.build(dict(answers, budget="unlimited"), self.catalog))
        custom = interview.build(dict(answers, budget="1000"), self.catalog)
        self.assertEqual(custom["token_budget"], 1000)
        self.assertEqual(self.catalog["token_budget"], 4000)
