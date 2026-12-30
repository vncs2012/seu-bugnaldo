"""Planos e execuções com histórico aprovado de um projeto descartável."""

import io
import json
from contextlib import redirect_stdout

from bugnaldo.cli import main
from bugnaldo.revision import digest, team_identity
from tests.test_batch import BatchFixture
from tests.test_policy import CATALOG


class ForecastCliTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.state = self.lab / "execucao.json"
        self.catalog = self.lab / "modelos.json"
        self.catalog.write_text(json.dumps({"models": CATALOG["models"]}))
        self.history = self.lab / "hist.json"
        self.profile = json.loads(self.team.read_text())
        self.options = ("--policy", self.catalog, "--history", self.history)
        self.spec = ("--task", "Corrigir saldo", "--accept", "Saldo positivo")
        self.data = self.samples()
        self.publish_fixture()

    def samples(self):
        agents = {item["id"]: item["agent"] for item in self.profile["roles"]}
        sources = {}
        for i, value in enumerate([100, 110, 120, 130, 140, 150, 200, 250]):
            rows = []
            for role, tokens in (("dev", value), ("tester", 90)):
                failed = int(role == "dev" and i == 0)
                reworked = int(role == "dev" and i == 1)
                rows.append(
                    dict(
                        agent=agents[role],
                        role=role,
                        model="medio",
                        risk="normal",
                        passed=1 - failed - reworked,
                        failed=failed,
                        reworked=reworked,
                        measured=1,
                        tokens=tokens,
                    )
                )
            sources[f"{i:032x}"] = rows
        return {
            "type": "bugnaldo-learning-v1",
            "team": team_identity(self.profile),
            "project": self.profile["project"],
            "sources": sources,
        }

    def publish_fixture(self):
        self.history.write_text(json.dumps(dict(self.data, digest=digest(self.data))))

    def plan(self, *args, code=0):
        return self.cli("plan", "--team", self.team, *self.spec, *self.options, *args, code=code)

    def run_cli(self, name, *args, code=0):
        return self.cli("run", name, "--state", self.state, "--team", self.team, *args, code=code)

    def start(self, *args, code=0):
        return self.run_cli("start", *self.spec, "--scope", "a.py", *self.options, *args, code=code)

    def finish(self, name, tokens, outcome="passed"):
        claim = self.run_cli("dispatch", "--allow-edit", "--brief")
        counts = self.lab / "counts.json"
        counts.write_text(
            json.dumps(
                tokens
                if isinstance(tokens, dict)
                else {"input_tokens": tokens - 10, "output_tokens": 10, "cached_input_tokens": 10}
            )
        )
        return self.run_cli(
            "report",
            "--ticket",
            claim["ticket"],
            "--instance",
            name,
            "--usage-file",
            counts,
            "--outcome",
            outcome,
            "--summary",
            "Simulação",
            "--evidence",
            "Conferido",
        )

    def test_plan_shows_source_margin_and_explains_more_than_raw_reservations(self):
        plan = self.plan("--token-budget", 350)
        self.assertEqual(plan["planned_reservations"], 300)
        self.assertFalse(plan["tight_budget"])
        pred = plan["forecast"]
        self.assertEqual((pred["historical_steps"], pred["total_steps"]), (2, 2))
        self.assertEqual(
            (pred["expected_tokens"], pred["retry_tokens"], pred["suggested_budget"]), (240, 50, 400)
        )
        self.assertTrue(pred["exceeds_limit"])
        self.assertEqual(pred["steps"][0]["p80"], 200)
        self.assertEqual(pred["steps"][0]["measured_sources"], 8)
        self.assertEqual(pred["steps"][1]["suggested_budget"], 150)
        self.assertNotIn("agent", str(pred))
        self.assertNotIn(str(self.lab), str(pred))
        short = self.plan("--token-budget", 350, "--compact")
        self.assertEqual(short["forecast"], {k: v for k, v in pred.items() if k != "steps"})
        self.assertEqual(plan["routing"], short["routing"])
        self.assertFalse(self.state.exists())

    def test_suggestions_do_not_set_or_raise_limits_without_explicit_authorization(self):
        self.assertIsNone(self.plan()["token_budget"])
        self.assertEqual(self.start()["forecast"]["limit_source"], "unlimited")
        self.assertIsNone(self.run_cli("budget")["budget"]["limit"])
        self.catalog.write_text(json.dumps(dict(CATALOG, token_budget=325)))
        self.assertEqual(self.plan("--auto-budget")["token_budget"], 325)
        self.state = self.lab / "outra.json"
        result = self.start("--auto-budget", "--token-budget", 310)
        self.assertEqual(result["budget"]["limit"], 310)
        self.assertEqual(result["forecast"]["limit_source"], "configured")
        self.assertEqual(result["forecast"]["progress"]["projected_shortfall"], 90)
        self.assertEqual(
            self.run_cli("budget", "--set", 450)["forecast"]["progress"]["projected_shortfall"], 0
        )

    def test_auto_budget_uses_effective_risk_and_preserves_the_agent_packet(self):
        managed = self.start("--auto-budget")
        self.assertEqual(managed["budget"]["limit"], 400)
        self.assertEqual(managed["forecast"]["limit_source"], "forecast")
        claim = self.run_cli("dispatch", "--allow-edit", "--brief")
        self.state = self.lab / "baseline.json"
        self.options = ("--policy", self.catalog)
        self.assertNotIn("forecast", self.start())
        baseline = self.run_cli("dispatch", "--allow-edit", "--brief")
        self.assertEqual(claim["packet"], baseline["packet"])
        self.assertNotIn("forecast", claim)
        self.state = self.lab / "invalid.json"
        self.start("--auto-budget", code=2)
        self.assertFalse(self.state.exists())
        self.options += ("--history", self.history)
        self.spec = ("--task", "Corrigir pagamento", "--accept", "Valor correto")
        plan = self.plan("--auto-budget", "--risk", "low")
        self.assertEqual(plan["risk"], "high")
        self.assertEqual(plan["token_budget"], 1500)
        self.assertEqual(plan["forecast"]["historical_steps"], 0)
        self.assertEqual([s["role"] for s in plan["forecast"]["steps"]].count("qa"), 2)

    def test_coverage_and_missing_sources_fail_back_independently_for_each_step(self):
        for i, rows in enumerate(self.data["sources"].values()):
            if i == 0:
                rows.pop()
            rows[0]["passed"] += 1
        self.publish_fixture()
        forecast = self.plan()["forecast"]
        self.assertEqual(forecast["historical_steps"], 0)
        self.assertEqual([s["reason"] for s in forecast["steps"]], ["low-coverage", "insufficient-sources"])
        self.assertEqual(forecast["suggested_budget"], 300)
        self.data["sources"] = {}
        self.publish_fixture()
        self.assertEqual(self.plan("--auto-budget")["token_budget"], 300)

    def test_snapshot_survives_file_changes_and_measures_exact_delta_after_all_steps(self):
        self.start("--auto-budget")
        self.history.write_text("{}")
        self.catalog.write_text("{}")
        view = self.run_cli("resume")
        self.assertEqual(view["forecast"]["suggested_budget"], 400)
        partial = self.finish("dev", 160)["forecast"]["progress"]
        self.assertEqual(partial["projected_tokens"], 310)
        self.assertIsNone(partial["actual_tokens"])
        progress = self.finish("tester", 100)["forecast"]["progress"]
        self.assertEqual(progress["actual_tokens"], 260)
        self.assertEqual(progress["delta_tokens"], 20)
        self.assertEqual(progress["budget_delta"], -140)
        self.assertEqual(progress["pending_tokens"], 0)
        status = self.run_cli("status", "--details")
        self.assertEqual(status["forecast"], self.run_cli("budget")["forecast"])
        usage = self.cli("usage", "--state", self.state)
        self.assertEqual(usage["forecast"]["delta_tokens"], 20)
        self.assertEqual(usage["forecast"]["actual_tokens"], usage["totals"]["total_tokens"])

    def test_failed_attempt_is_measured_and_retry_reprices_pending_model(self):
        self.start("--token-budget", 500)
        failure = self.finish("dev", 120, "failed")
        self.assertIsNone(failure["forecast"]["progress"]["actual_tokens"])
        self.run_cli("retry", "--step", "s1")
        view = self.run_cli("budget")["forecast"]
        self.assertEqual(view["steps"][0]["model"], "medio")
        self.assertEqual(view["revised_steps"][0]["model"], "forte")
        self.assertEqual(view["progress"]["pending_tokens"], 450)
        self.assertEqual(view["progress"]["projected_shortfall"], 70)
        self.run_cli("budget", "--set", 600)
        self.finish("correcao", 180)
        done = self.finish("teste", 100)
        self.assertEqual(done["forecast"]["progress"]["actual_tokens"], 400)
        self.assertEqual(done["forecast"]["progress"]["budget_delta"], 0)

    def test_partial_or_interrupted_attempt_never_becomes_an_actual_total(self):
        self.start("--auto-budget")
        self.finish("dev", {"input_tokens": 90})
        result = self.finish("tester", 100)
        self.assertEqual(result["status"], "reported")
        self.assertEqual(result["budget"]["reserved"], 60)
        self.assertIsNone(result["forecast"]["progress"]["actual_tokens"])
        self.assertIsNone(self.cli("usage", "--state", self.state)["forecast"]["delta_tokens"])

    def test_forecast_tampering_or_wrong_history_prevents_dispatch(self):
        self.start("--auto-budget")
        state = json.loads(self.state.read_text())
        state["forecast"]["initial_limit"] = 9000
        self.state.write_text(json.dumps(state))
        self.run_cli("dispatch", "--allow-edit", "--brief", code=2)
        self.data["team"] = "d" * 64
        self.publish_fixture()
        self.plan(code=2)

    def test_large_estimate_never_overflows_or_bypasses_a_configured_limit(self):
        for rows in self.data["sources"].values():
            rows[0]["tokens"] = 2**63
        self.publish_fixture()
        self.start("--auto-budget", code=2)
        self.assertFalse(self.state.exists())
        result = self.start("--auto-budget", "--token-budget", 500)
        self.assertEqual(result["budget"]["limit"], 500)
        self.assertGreater(result["forecast"]["suggested_budget"], 2**63)

    def test_auto_budget_for_each_batch_job_excludes_shared_review_and_respects_manifest(self):
        self.tasks = [dict(self.tasks[0], token_budget=350), self.tasks[1]]
        flags = (*self.options, "--auto-budget")
        plan = self.batch("plan", *flags, "--compact")
        self.assertNotIn("steps", plan["tasks"][0]["forecast"])
        self.assertEqual([t["token_budget"] for t in plan["tasks"]], [350, 400])
        self.assertEqual(plan["review_routing"]["model"], "medio")
        batch = self.batch("start", *flags)
        self.assertEqual([t["budget"]["limit"] for t in batch["tasks"]], [350, 400])
        self.assertEqual(self.batch("budget", "--id", "a")["forecast"]["progress"]["projected_shortfall"], 50)
        self.assertEqual(self.batch("budget", "--id", "b")["forecast"]["progress"]["projected_shortfall"], 0)
        old = self.history.read_bytes()
        for role in ("dev", "tester"):
            claim = self.dispatch("a", "--allow-edit")
            self.assertNotIn("forecast", claim["packet"])
            usage = self.lab / "usage"
            usage.write_text(json.dumps({"input_tokens": 110, "output_tokens": 10}))
            self.report(claim, role, "--usage-file", usage)
        costs = self.batch("costs", "--compact")
        self.assertEqual(costs["tasks"][0]["forecast"]["delta_tokens"], 0)
        self.assertIsNone(costs["tasks"][1]["forecast"]["actual_tokens"])
        self.assertEqual(self.history.read_bytes(), old)

    def test_history_follows_team_models_without_increasing_cost_of_unrelated_tasks(self):
        upgraded = self.lab / "nova.json"
        self.cli(
            "team",
            "models",
            "--team",
            self.team,
            "--models",
            self.catalog,
            "--set",
            "preference=equilíbrio",
            "--set",
            "budget=sem limite",
            "--set",
            "confirm_models=sim",
            "--out",
            upgraded,
        )
        self.team = upgraded
        self.options = ("--history", self.history)
        self.assertEqual(self.plan("--auto-budget")["token_budget"], 400)
        self.assertEqual(self.plan("--risk", "low", "--auto-budget")["token_budget"], 160)

    def test_terminal_reports_the_initial_forecast_and_progress(self):
        def human(*args):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(
                    main([*map(str, args), "--repo", str(self.repo), "--team", str(self.team)]), 0
                )
            return out.getvalue()

        plan = human("plan", *self.spec, *self.options, "--auto-budget")
        self.assertIn("orçamento sugerido 400", plan)
        self.assertIn("P80 200", plan)
        self.start("--auto-budget")
        self.assertIn("Total projetado", human("run", "budget", "--state", self.state))
