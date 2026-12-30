"""Política opcional do plano ao cliente, lote, aprendizado e retomada."""

import json
from decimal import Decimal
from unittest.mock import patch

from bugnaldo import checks, codex_exec
from tests.test_batch import BatchFixture, PASSED

CATALOG = {
    "token_budget": 1000,
    "models": [
        {"id": "leve", "tier": 1, "reserve": 80, "rates": ["1", "0.1", "3"]},
        {"id": "medio", "tier": 2, "reserve": 150, "rates": ["2", "1", "10"]},
        {"id": "forte", "tier": 3, "reserve": 300, "rates": ["4", "2", "20"]},
    ],
}
COUNTS = {"input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 30}


class PolicyTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.state = self.lab / "state.json"
        self.policy = self.lab / "catalogo.json"
        self.policy.write_text(json.dumps(CATALOG))
        self.history = self.lab / "history.json"
        self.counts = self.lab / "usage.json"
        self.counts.write_text(json.dumps(COUNTS))
        self.spec = ["--task", "Corrigir o saldo", "--accept", "Saldo igual a dois"]
        self.config = ["--policy", self.policy]

    def run_cmd(self, op, *args, code=0):
        return self.cli("run", op, "--team", self.team, "--state", self.state, *args, code=code)

    def start(self, *args, code=0):
        return self.run_cmd("start", *self.spec, "--scope", "a.py", *args, code=code)

    def dispatch_run(self, *args, code=0):
        return self.run_cmd("dispatch", "--brief", "--allow-edit", *args, code=code)

    def reply(self, claim, instance, *args, outcome="passed", code=0):
        return self.run_cmd(
            "report",
            "--ticket",
            claim["ticket"],
            "--instance",
            instance,
            "--summary",
            "Relato privado de teste",
            "--evidence",
            "Evidência privada",
            "--outcome",
            outcome,
            *args,
            code=code,
        )

    def learn(self, *args, code=0, batch=False):
        source = ["--dir", self.root] if batch else ["--state", self.state]
        return self.cli("learn", "--team", self.team, *source, "--out", self.history, *args, code=code)

    def plan(self, *args, code=0):
        return self.cli("plan", *self.spec, "--team", self.team, *self.config, *args, code=code)

    def test_risk_is_effective_and_catalog_errors_have_no_side_effect(self):
        self.assertEqual(self.plan("--risk", "low")["routing"][0]["model"], "leve")
        plan = self.cli(
            "plan",
            "--team",
            self.team,
            "--task",
            "Alterar permissão de pagamento",
            "--accept",
            "Restringir perfil",
            "--risk",
            "low",
            *self.config,
        )
        self.assertEqual(plan["risk"], "high")
        self.assertEqual({x["model"] for x in plan["routing"]}, {"forte"})
        model = CATALOG["models"][1]
        for bad in [
            {},
            {"models": [model, model]},
            {"models": [dict(model, id="--config")]},
            {"models": [dict(model, id="sk-invalidoabc")]},
            {"models": [dict(model, tier=True)]},
            {"models": [dict(model, roles=["tester"])]},
            {"models": [dict(model, rates=["NaN", "0", "1"])]},
            {"models": [dict(model, reserve=-1)]},
            {"models": [model], "token_budget": False},
            {"models": [model], "command": "desconhecido"},
        ]:
            with self.subTest(config=bad):
                self.policy.write_text(json.dumps(bad))
                self.start(*self.config, code=2)
                self.assertFalse(self.state.exists())
        self.start("--token-budget", 90, code=2)
        self.start("--history", self.history, code=2)

    def test_policy_does_not_expand_the_worker_packet(self):
        self.start()
        baseline = self.dispatch_run()
        self.state = self.lab / "with_policy.json"
        self.start(*self.config)
        managed = self.dispatch_run()
        self.assertEqual(baseline["packet"], managed["packet"])
        self.assertNotIn("routing", baseline)
        self.assertIn("routing", managed)

    def test_batch_plan_warns_when_the_reviewer_has_no_eligible_model(self):
        models = [dict(CATALOG["models"][1], roles=["dev", "tester"])]
        self.policy.write_text(json.dumps({"models": models}))
        plan = self.batch("plan", *self.config)
        self.assertIn("Parecer", plan["warnings"][0])
        self.assertFalse(self.root.exists())

    def test_snapshot_explicit_actual_and_uniform_override(self):
        initial = self.start(*self.config)
        self.assertEqual(initial["routing"]["s1"]["model"], "medio")
        self.policy.write_text("{}")
        first = self.dispatch_run()
        self.assertEqual(first["budget"]["reserved"], 150)
        self.assertNotIn("models", str(first["packet"]))
        self.assertNotIn("medio", str(first["packet"]))
        self.run_cmd("budget", "--set", 2000, code=2)
        self.reply(first, "dev", "--model=-invalido", code=2)
        view = self.reply(first, "dev", "--model", "forte", "--usage-file", self.counts)
        self.assertEqual(view["budget"]["remaining"], 870)
        self.reply(self.dispatch_run(), "test", "--usage-file", self.counts)
        report = self.cli("usage", "--state", self.state, "--details")
        self.assertEqual(report["details"][0]["model"], "medio")
        self.assertEqual(report["details"][0]["actual_model"], "forte")
        self.assertEqual(Decimal(report["estimated_cost"]), Decimal("0.00144"))
        self.assertEqual(len(report["by_model"]), 2)
        sim = self.cli("usage", "--state", self.state, "--rates", 1, 1, 1)
        self.assertEqual(Decimal(sim["estimated_cost"]), Decimal("0.00026"))

    def test_fixed_budget_holds_unreported_reservation_and_resumes_after_increase(self):
        self.start("--token-budget", 250, "--reserve-tokens", 150)
        view = self.reply(self.dispatch_run(), "dev")
        self.assertEqual(view["status"], "halted")
        self.assertEqual(view["budget"]["reserved"], 150)
        self.assertEqual(view["ready"], [])
        before = self.state.read_bytes()
        with patch.object(codex_exec, "execute") as execute:
            self.run_cmd("codex", "--allow-exec", code=2)
            execute.assert_not_called()
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(self.run_cmd("budget", "--set", 300)["budget"]["remaining"], 150)
        self.assertEqual(self.run_cmd("resume")["ready"], ["s2"])
        self.reply(self.dispatch_run(), "tester", "--usage-file", self.counts)
        self.assertEqual(self.run_cmd("budget")["budget"]["remaining"], 20)

    def test_multiple_retries_follow_the_last_model_and_retain_the_floor(self):
        self.start(*self.config, "--risk", "low", "--token-budget", 2000)
        for number, model in enumerate(("leve", "medio", "forte", "forte")):
            claim = self.dispatch_run()
            self.assertEqual(claim["routing"]["model"], model)
            self.reply(claim, "autor-" + str(number), "--usage-file", self.counts, outcome="failed")
            self.run_cmd("retry", "--step", "s1")

    def test_model_reported_outside_the_catalog_is_not_priced_like_the_suggestion(self):
        self.start(*self.config)
        self.reply(self.dispatch_run(), "dev", "--usage-file", self.counts, "--model", "externo")
        report = self.cli("usage", "--state", self.state, "--details")
        self.assertEqual(report["by_model"][0]["model"], "externo")
        self.assertNotIn("rates", report["details"][0])
        self.assertIsNone(report["estimated_cost"])

    def test_retry_escalates_before_real_adapter_and_records_overrun(self):
        self.start(*self.config, "--token-budget", 450)
        self.reply(self.dispatch_run(), "dev", "--usage-file", self.counts, outcome="failed")
        self.run_cmd("retry", "--step", "s1")
        with patch.object(
            codex_exec, "execute", return_value=dict(PASSED, usage=dict(COUNTS, output_tokens=300))
        ) as execute:
            response = self.run_cmd("codex", "--allow-exec", "--allow-edit")
        self.assertEqual(execute.call_args.kwargs["model"], "forte")
        self.assertEqual(response["budget"]["spent"], 530)
        self.assertEqual(response["budget"]["overrun"], 80)
        self.assertFalse(response["ready"])
        self.dispatch_run(code=2)
        self.run_cmd("budget", "--set", 680)
        self.assertEqual(self.dispatch_run()["routing"]["model"], "medio")

    def test_reservations_serialize_and_keep_the_budget_of_other_task_available(self):
        self.tasks = [dict(self.tasks[0], token_budget=190), self.tasks[1]]
        self.assertTrue(self.batch("plan", *self.config)["tasks"][0]["tight_budget"])
        self.batch("start", *self.config)
        claim = self.dispatch("a", "--allow-edit")
        self.report(claim, "dev-a", "--usage-file", self.counts)
        status = self.batch("status")
        self.assertEqual(status["ready"], ["b"])
        self.assertEqual(status["tasks"][0]["budget"]["remaining"], 60)
        self.assertEqual(status["tasks"][1]["budget"]["remaining"], 1000)
        self.dispatch("a", code=2)
        self.batch("budget", "--id", "a", "--set", 280)
        self.assertEqual(self.batch("status")["ready"], ["a", "b"])
        self.assertEqual(self.dispatch("a")["budget"]["remaining"], 0)
        self.batch("budget", "--id", "a", "--set", 999, code=2)
        self.assertEqual(self.batch("budget", "--id", "b")["budget"]["remaining"], 1000)

    def test_parallel_validations_never_spend_the_same_reservation(self):
        self.start("--risk", "high", "--parallel", 3, "--token-budget", 450, "--reserve-tokens", 150)
        for name in ("prep", "dev"):
            self.reply(self.dispatch_run(), name)
        self.assertGreaterEqual(len(self.run_cmd("status")["ready"]), 2)
        claim = self.dispatch_run()
        self.assertEqual(claim["budget"]["remaining"], 0)
        self.dispatch_run(code=2)
        self.assertEqual(self.run_cmd("budget")["budget"]["reserved"], 450)

    def test_learn_is_aggregate_private_idempotent_and_influences_a_new_plan(self):
        for i in range(8):
            self.state = self.lab / f"run-{i}.json"
            self.start(*self.config)
            self.reply(self.dispatch_run(), "dev", "--usage-file", self.counts, outcome="failed")
            if i == 0:
                self.assertFalse(self.learn()["applied"])
                self.assertFalse(self.history.exists())
            self.assertEqual(self.learn("--apply")["sources"], i + 1)
            self.assertFalse(self.learn("--apply")["applied"])
            if i == 6:
                self.assertEqual(self.plan("--history", self.history)["routing"][0]["model"], "medio")
        text = self.history.read_text()
        for private in ("Corrigir o saldo", "Relato privado", "Evidência privada", "a.py", str(self.lab)):
            self.assertNotIn(private, text)
        next_plan = self.plan("--history", self.history)
        self.assertEqual(next_plan["routing"][0]["model"], "forte")
        self.assertEqual(next_plan["routing"][0]["reason"], "history_avoid")
        self.assertEqual(next_plan["routing"][0]["baseline"], {"model": "medio", "samples": 8, "passed": 0})
        self.assertEqual(self.plan()["routing"][0]["model"], "medio")
        self.state = self.lab / "novo.json"
        self.start(*self.config, "--history", self.history)
        self.history.write_text("{}")
        self.plan("--history", self.history, code=2)
        self.assertEqual(self.dispatch_run()["routing"]["model"], "forte")
        self.learn("--apply", code=2)

    def test_learning_replaces_resumed_run_and_finding_is_not_a_reviewer_failure(self):
        self.start(*self.config)
        self.reply(self.dispatch_run(), "dev", outcome="failed")
        self.learn("--apply")
        self.run_cmd("retry", "--step", "s1")
        self.reply(self.dispatch_run(), "other")
        self.reply(self.dispatch_run(), "tester", outcome="failed")
        updated = self.learn("--apply")
        self.assertEqual(updated["sources"], 1)
        self.assertEqual(sum(r["failed"] for r in updated["observations"]), 1)
        self.assertEqual(sum(r["passed"] for r in updated["observations"]), 1)
        self.assertEqual([r["role"] for r in updated["observations"] if r["passed"]], ["tester"])
        team = json.loads(self.team.read_text())
        team["business"] = "Outro contexto"
        self.team.write_text(json.dumps(team))
        self.plan("--history", self.history, code=2)

    def test_batch_rework_and_shared_review_have_separate_model_costs(self):
        self.tasks = [self.tasks[0]]
        self.batch("start", *self.config)

        def simulate(tree, packet, *, timeout, model):
            if packet["code_access"] == "scoped-edit":
                (tree / "a.py").write_text("saldo = 2\n")
            return dict(PASSED, usage=COUNTS)

        with patch.object(codex_exec, "execute", side_effect=simulate):
            for _ in range(2):
                self.batch("codex", "--allow-edit", "--allow-exec")
        self.batch("rework", "--id", "a", "--reason", "Ajustar estoque", "--apply")
        self.assertEqual(self.batch("status")["tasks"][0]["routing"]["model"], "forte")
        with patch.object(codex_exec, "execute", side_effect=simulate):
            for _ in range(2):
                self.batch("codex", "--allow-edit", "--allow-exec")
        self.batch("integrate")
        with patch.object(
            checks,
            "compare",
            return_value={
                "base": {"status": "passed"},
                "candidate": {"status": "passed", "locations": []},
                "classification": "passed",
            },
        ):
            self.batch("test", "--allow-exec", "--", "python3", "-B", "-m", "unittest")
        claim = self.batch("ai-review", "--dispatch")
        self.assertEqual(claim["routing"]["model"], "medio")
        self.batch(
            "ai-report",
            "--ticket",
            claim["ticket"],
            "--instance",
            "indep",
            "--outcome",
            "passed",
            "--summary",
            "Conferido",
            "--evidence",
            "a [1] passed a.py:1 — saldo positivo",
            "--usage-file",
            self.counts,
            "--model",
            "forte",
        )
        report = self.batch("costs", "--details")
        self.assertEqual(Decimal(report["rework"]["estimated_cost"]), Decimal("0.00192"))
        self.assertEqual(Decimal(report["total"]["estimated_cost"]), Decimal("0.00384"))
        self.assertEqual(self.batch("budget", "--id", "a")["budget"]["spent"], 520)
        learned = self.learn("--apply", batch=True)
        self.assertEqual(sum(item["reworked"] for item in learned["observations"]), 1)
        self.assertTrue(any(item["agent"] == "independent-review" for item in learned["observations"]))
