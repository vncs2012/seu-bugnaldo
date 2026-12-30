"""Da entrevista à delegação com um catálogo e um checkout descartáveis."""

import io
import json
from contextlib import redirect_stdout
from unittest.mock import patch

from bugnaldo.cli import main
from tests.test_batch import BatchFixture
from tests.test_policy import CATALOG


class SetupTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.draft = self.lab / "entrevista.json"
        self.catalog = self.lab / "catalogo.json"
        self.catalog.write_text(json.dumps(CATALOG))
        self.out = self.lab / "nova.json"
        self.revise = ("team", "models", "--team", self.team)
        self.guided = (
            "init",
            "--set",
            "business=Loja",
            "--set",
            "rules=Evitar pagamentos duplicados",
            "--set",
            "knowledge=nenhuma",
            "--set",
            "reuse=independent",
            "--set",
            "mode=economic",
            "--set",
            "required=nenhum",
        )
        self.task = ("--task", "Corrigir saldo", "--accept", "Saldo positivo")
        self.quality = ("--set", "preference=qualidade", "--set", "budget=catálogo")
        self.approve = ("--set", "confirm_models=sim")
        self.inline = "models=leve:1:80,medio:2:150,forte:3:300"

    def configure(self):
        return self.cli(
            *self.revise, "--models", self.catalog, *self.quality, *self.approve, "--out", self.out
        )

    def test_comparison_uses_the_same_work_without_making_up_missing_rates(self):
        opts = (*self.revise, "--draft", self.draft)
        self.assertEqual(self.cli(*opts)["next"]["key"], "models")
        answer = self.cli(*opts, "--resume", "--models", self.catalog, "--compact")
        estimates = answer["next"]["comparison"]
        self.assertEqual(estimates["economic"], {"reserve": 300, "reference_cost": "0.003"})
        self.assertEqual(estimates["quality"], {"reserve": 600, "reference_cost": "0.012"})
        no_rates = self.cli(*self.revise, "--set", self.inline)["next"]["comparison"]
        self.assertIsNone(no_rates["economic"]["reference_cost"])
        self.assertNotIn("rates", str(answer))

    def test_inferred_agent_keeps_its_metadata_in_a_new_team_copy(self):
        home = self.lab / "codex"
        (home / "agents").mkdir(parents=True)
        agent = home / "agents/backend.toml"
        agent.write_text('name="backend"\ndescription="Serviços"\ndeveloper_instructions="Teste"\n')
        original = agent.read_bytes()
        path = self.lab / "inferencia.json"
        user = ("--codex-home", home)
        self.cli("init", *user, "--out", path)
        self.cli(
            "team",
            "models",
            *user,
            "--team",
            path,
            "--models",
            self.catalog,
            *self.quality,
            *self.approve,
            "--out",
            self.out,
        )
        revised = json.loads(self.out.read_text())
        self.assertEqual(revised["roles"][0]["origin"], "existing")
        revised.pop("model_policy")
        self.assertEqual(revised, json.loads(path.read_text()))
        self.assertEqual(agent.read_bytes(), original)

    def test_guided_uses_risk_separately_from_validation_and_needs_confirmation(self):
        opts = ("--models", self.catalog, "--draft", self.draft, "--out", self.out)
        first = self.cli(*self.guided, *opts, "--compact")
        self.assertEqual(first["next"]["recommendation"]["value"], "quality")
        self.assertFalse(self.out.exists())
        self.catalog.write_text("{}")
        resume = ("init", "--draft", self.draft, "--resume", "--out", self.out)
        self.cli(*resume, "--models", self.catalog, code=2)
        pending = self.cli(*resume, *self.quality, "--compact")
        self.assertEqual(pending["next"]["key"], "confirm_models")
        self.assertFalse(self.out.exists())
        self.assertNotIn("rates", str(pending))
        self.assertNotIn("model_policy", str(pending))
        self.assertIn("1500", str(pending["model_preview"]["warnings"]))
        self.assertEqual(pending["model_preview"]["choices"][0]["low"], ["forte", 300])
        result = self.cli(*resume, *self.approve)
        self.assertTrue(result["saved_team"])
        saved = json.loads(self.out.read_text())
        self.assertEqual(saved["mode"], "economic")
        self.assertEqual(saved["model_policy"]["preference"], "quality")
        self.assertEqual(saved["model_policy"]["token_budget"], 1000)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        self.assertFalse(result["installed"])

    def test_legacy_draft_can_opt_in_and_inline_budget_suggests_complete_plan(self):
        self.cli(*self.guided, "--draft", self.draft)
        self.assertEqual(json.loads(self.draft.read_text())["type"], "interview-v1")
        resume = ("init", "--resume", "--draft", self.draft)
        start = self.cli(*resume, "--models")
        self.assertEqual(start["next"]["key"], "models")
        hint = self.cli(*resume, "--set", self.inline, "--set", "preference=economia")
        self.assertEqual(hint["next"]["recommendation"]["value"], "1500")
        self.cli(*resume, "--set", "budget=1500", *self.approve, "--out", self.out)
        plan = self.cli("plan", "--team", self.out, *self.task, "--risk", "high")
        self.assertEqual(plan["planned_reservations"], 1500)
        self.assertFalse(plan["tight_budget"])
        self.assertEqual({item["model"] for item in plan["routing"]}, {"forte"})

    def test_terminal_pauses_then_corrects_before_saving(self):
        base = [
            *map(str, self.revise),
            "--repo",
            str(self.repo),
            "--draft",
            str(self.draft),
            "--out",
            str(self.out),
        ]
        log = io.StringIO()
        with redirect_stdout(log), patch("builtins.input", side_effect=["leve:1:80,forte:3:300", "/pausa"]):
            self.assertEqual(main(base), 0)
        self.assertFalse(self.out.exists())
        replies = ["qualidade", "catálogo", "400", "/corrigir preference=econômico", "sim"]
        with redirect_stdout(log), patch("builtins.input", side_effect=replies):
            self.assertEqual(main([*base, "--resume"]), 0)
        self.assertIn("Prévia de modelos", log.getvalue())
        self.assertIn("O catálogo não tem limite", log.getvalue())
        self.assertEqual(json.loads(self.out.read_text())["model_policy"]["preference"], "economic")

    def test_draft_rejects_different_team_or_catalog_and_any_answer_change_reopens_confirmation(self):
        opts = (*self.revise, "--draft", self.draft)
        self.cli(*opts, "--models", self.catalog, *self.quality, *self.approve)
        first = self.draft.read_bytes()
        alternate = self.lab / "outra.json"
        self.cli(
            "team",
            "refine",
            "--team",
            self.team,
            "--role",
            "dev",
            "--instruction",
            "Observe saldo.",
            "--out",
            alternate,
        )
        self.cli("team", "models", "--team", alternate, "--draft", self.draft, "--resume", code=2)
        self.cli("init", "--draft", self.draft, "--resume", code=2)
        self.catalog.write_text(json.dumps(dict(CATALOG, token_budget=3000)))
        self.cli(*opts, "--resume", "--models", self.catalog, code=2)
        self.assertEqual(first, self.draft.read_bytes())
        resumed = self.cli(*opts, "--resume", "--set", "budget=2000", "--out", self.out)
        self.assertFalse(self.out.exists())
        self.assertEqual(resumed["next"]["key"], "confirm_models")
        data = json.loads(self.draft.read_text())
        data["answers"]["confirm_models"] = "yes"
        self.draft.write_text(json.dumps(data))
        self.cli(*opts, "--resume", "--out", self.out, code=2)
        self.assertFalse(self.out.exists())

    def test_rejection_preserves_the_source_and_explicit_client_restores_default(self):
        self.configure()
        initial = self.out.read_bytes()
        revised = self.lab / "revisada.json"
        opts = ("team", "models", "--team", self.out, "--out", revised)
        rejected = self.cli(*opts, *self.quality, "--set", "confirm_models=não")
        self.assertFalse(rejected["saved_team"])
        self.assertFalse(revised.exists())
        self.assertEqual(rejected["team"]["model_policy"]["preference"], "quality")
        result = self.cli(*opts, "--set", "preference=padrão")
        self.assertEqual(result["model_decision"], "client")
        self.assertNotIn("model_policy", result["team"])
        self.assertNotIn("routing", self.cli("plan", "--team", revised, *self.task))
        self.assertEqual(initial, self.out.read_bytes())
        for args in (
            ("--set", "models=padrão"),
            ("--models", self.catalog, *self.quality, "--set", "confirm_models=não"),
        ):
            self.assertNotIn("model_policy", self.cli(*self.guided, *args)["team"])

    def test_invalid_input_is_atomic_no_secret_or_profile_mutation(self):
        opts = (*self.revise, "--draft", self.draft)
        self.cli(*opts)
        initial = self.draft.read_bytes()
        for bad in (
            "models=sk-ficticio:3:50",
            "preference=talvez",
            "budget=-1",
            "budget=catálogo",
            "confirm_models=sim",
            "role=dev",
            "mode=economic",
        ):
            with self.subTest(answer=bad):
                result = self.cli(*opts, "--resume", "--set", self.inline, "--set", bad, code=2)
                self.assertNotIn("sk-ficticio", str(result))
                self.assertEqual(initial, self.draft.read_bytes())
        same = self.team.read_bytes()
        self.cli(*self.revise, "--out", self.team, code=2)
        self.assertEqual(same, self.team.read_bytes())
        self.cli(*self.revise, "--models", self.repo / "a.py", code=2)
        self.cli(*self.revise, "--out", self.repo / "out.json", code=2)
        self.cli("init", "--strategy", "quick", "--models", code=2)
        self.assertFalse((self.repo / "out.json").exists())

    def test_catalog_revalidation_rejects_bad_policy_and_forged_runtime_data(self):
        data = json.loads(self.team.read_text())
        for invalid in (
            [],
            None,
            dict(CATALOG, preference="auto"),
            dict(CATALOG, history=[]),
            dict(CATALOG, session="id"),
            dict(CATALOG, preference=[]),
        ):
            with self.subTest(value=invalid):
                self.out.write_text(json.dumps(dict(data, model_policy=invalid)))
                self.cli("plan", "--team", self.out, *self.task, code=2)

    def test_proposal_reuses_roles_and_does_not_change_installed_profiles(self):
        before = self.team.read_bytes()
        revised = self.configure()["team"]
        revised.pop("model_policy")
        self.assertEqual(revised, json.loads(before))
        self.assertEqual(before, self.team.read_bytes())
        dest = self.lab / "perfis"

        def apply(team):
            return self.cli("team", "apply", "--team", team, "--dest", dest)

        apply(self.team)
        self.assertTrue(all(item["action"] == "unchanged" for item in apply(self.out)["files"]))
        refined = self.cli("team", "refine", "--team", self.out, "--role", "tester", "--require")
        self.assertEqual(refined["team"]["model_policy"]["preference"], "quality")

    def test_auto_policy_and_override_do_not_enlarge_the_agent_packet(self):
        self.configure()

        def dispatch(team, name):
            opts = ("--team", team, "--state", self.lab / name)
            self.cli("run", "start", *opts, *self.task, "--scope", "a.py")
            return self.cli("run", "dispatch", *opts, "--allow-edit", "--brief")

        old = dispatch(self.team, "old")
        new = dispatch(self.out, "new")
        self.assertEqual(old["packet"], new["packet"])
        self.assertNotIn("routing", old)
        self.assertEqual(new["routing"]["model"], "forte")
        self.assertEqual(new["budget"]["reserved"], 300)
        self.catalog.write_text(json.dumps({"models": [{"id": "outro", "tier": 3, "reserve": 250}]}))
        opts = ("plan", "--team", self.out, *self.task)
        overridden = self.cli(*opts, "--policy", self.catalog)
        self.assertEqual(overridden["routing"][0]["model"], "outro")
        self.assertEqual(overridden["token_budget"], 1000)
        self.assertEqual(self.cli(*opts, "--token-budget", 160)["routing"][0]["model"], "medio")
        self.assertEqual(self.cli(*opts)["routing"][0]["model"], "forte")
        self.cli(*opts, "--reserve-tokens", 30, code=2)

    def test_batch_uses_approved_policy_for_tasks_and_independent_review(self):
        self.configure()
        self.team = self.out
        self.tasks = [dict(self.tasks[0], token_budget=200), self.tasks[1]]
        plan = self.batch("plan")
        self.assertEqual(plan["review_routing"]["model"], "forte")
        self.assertEqual([task["routing"][0]["model"] for task in plan["tasks"]], ["medio", "forte"])
        self.batch("start")
        self.assertEqual(self.dispatch("a", "--allow-edit")["routing"]["model"], "medio")
        self.assertEqual(self.dispatch("b", "--allow-edit")["routing"]["model"], "forte")

    def test_prior_history_and_memory_survive_a_model_only_revision(self):
        state = self.lab / "run"
        source = ("--team", self.team, "--state", state)
        self.cli("run", "start", *source, *self.task, "--scope", "a.py", "--policy", self.catalog)
        for i in (1, 2):
            claim = self.cli("run", "dispatch", *source, "--allow-edit", "--brief")
            self.cli(
                "run",
                "report",
                *source,
                "--ticket",
                claim["ticket"],
                "--instance",
                f"user-{i}",
                "--outcome",
                "passed",
                "--summary",
                "Conferido",
                "--evidence",
                "Saldo positivo",
            )
        history = self.lab / "historico"
        memory = self.lab / "memoria"
        note = self.lab / "proposta"
        self.cli("learn", *source, "--out", history, "--apply")
        self.cli(
            "memory", "propose", *source, "--step", "s1", "--text", "Conferir saldo positivo.", "--out", note
        )
        self.cli("memory", "approve", "--team", self.team, "--proposal", note, "--store", memory)
        self.configure()
        plan = self.cli("plan", "--team", self.out, *self.task, "--history", history, "--token-budget", 200)
        self.assertEqual(plan["routing"][0]["samples"], 1)
        recalled = self.cli(
            "memory", "recall", "--team", self.out, "--role", "dev", "--query", "saldo", "--store", memory
        )
        self.assertEqual(recalled["items"][0]["text"], "Conferir saldo positivo.")
        self.cli("run", "resume", "--team", self.out, "--state", state, code=2)
        self.assertEqual(self.cli("run", "resume", *source)["status"], "reported")
