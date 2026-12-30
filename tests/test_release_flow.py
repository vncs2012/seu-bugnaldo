"""Fluxo compacto da versão estável em checkouts temporários."""

import contextlib
import io
import json
import os
import tomllib
from pathlib import Path
from unittest.mock import patch
from bugnaldo.cli import main
from tests.test_batch import BatchFixture


class ReleaseTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.state = self.lab / "exec.json"

    def command(self, op, *args, code=0):
        return self.cli("run", op, "--state", self.state, "--team", self.team, *args, code=code)

    def start(self, *args):
        self.command(
            "start", "--task", "Corrigir saldo", "--accept", "Saldo positivo", "--scope", "a.py", *args
        )

    def finish(self, name, outcome="passed"):
        ticket = self.command("dispatch", "--brief", "--allow-edit")["ticket"]
        return self.command(
            "report",
            "--ticket",
            ticket,
            "--instance",
            name,
            "--outcome",
            outcome,
            "--summary",
            "Texto reservado",
            "--evidence",
            "Prova interna",
        )

    def test_self_test_in_temporary_directory_does_not_install_into_home(self):
        path = Path(os.environ["CODEX_HOME"])
        before = list(path.rglob("*"))
        with patch("bugnaldo.codex_exec.execute") as execute:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["self-test", "--json"]), 0)
            execute.assert_not_called()
        data = json.loads(out.getvalue())
        self.assertTrue(data["simulated"])
        self.assertEqual(data["tokens"], 220)
        self.assertEqual(data["checks"][-1], "reversão")
        self.assertEqual(list(path.rglob("*")), before)

    def test_package_version(self):
        version = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())[
            "project"
        ]["version"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["doctor", "--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["version"], version)

    def test_next_is_read_only_and_does_not_return_the_task_or_ticket(self):
        self.start()
        before = self.state.read_bytes()
        data = self.command("next")
        self.assertEqual(data["action"], "dispatch")
        self.assertEqual(data["ready"][0]["role"], "dev")
        self.assertNotIn("Corrigir saldo", str(data))
        self.assertEqual(self.state.read_bytes(), before)
        claim = self.command("dispatch", "--brief", "--allow-edit")
        waiting = self.command("next")
        self.assertEqual(waiting["action"], "wait")
        self.assertEqual(waiting["running"], ["s1"])
        self.assertNotIn(claim["ticket"], str(waiting))

    def test_review_after_completion_and_compact_cost_gaps(self):
        self.start()
        self.finish("autor")
        self.assertEqual(self.command("next")["ready"][0]["role"], "tester")
        self.finish("testes")
        result = self.command("next")
        self.assertEqual(result["action"], "review")
        self.assertFalse(result["verified"])
        self.assertNotIn("Prova interna", str(result))
        report = self.cli("usage", "--state", self.state, "--compact")
        self.assertEqual(report["unmeasured_attempts"], 2)
        self.assertEqual(report["unpriced_attempts"], 2)
        self.assertIsNone(report["estimated_cost"])
        self.cli("usage", "--state", self.state, "--compact", "--details", code=2)

    def test_failure_stale_and_balance_have_distinct_actions(self):
        self.start("--reserve-tokens", 100, "--token-budget", 100)
        self.finish("autor", "failed")
        self.assertEqual(self.command("next")["action"], "failure")
        self.command("retry", "--step", "s1")
        self.assertEqual(self.command("next")["action"], "budget")
        self.command("budget", "--set", 300)
        self.assertEqual(self.command("next")["action"], "dispatch")
        (self.repo / "b.py").write_text("outro = 2")
        self.assertEqual(self.command("next")["action"], "stale")

    def test_batch_can_progress_despite_one_blocked_task(self):
        self.tasks = self.tasks[:2]
        self.tasks[0]["token_budget"] = 100
        self.batch("start", "--reserve-tokens", 100)
        before = {p: p.read_bytes() for p in self.root.glob("*.json")}
        self.assertEqual([x["id"] for x in self.batch("next")["ready"]], ["a", "b"])
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.report(self.dispatch("a", "--allow-edit"), "autor")
        result = self.batch("next")
        self.assertEqual(result["action"], "dispatch")
        self.assertEqual(result["blocked"], {"a": "budget"})
        self.assertEqual([x["id"] for x in result["ready"]], ["b"])
        self.batch("budget", "--id", "a", "--set", 300)
        self.report(self.dispatch("a"), "testes")
        self.report(self.dispatch("b", "--allow-edit"), "autor-b")
        self.report(self.dispatch("b"), "testes-b")
        self.assertEqual(self.batch("next")["action"], "batch_review")
