"""Safety and recovery contract for independent task chaining."""

import json
from unittest.mock import patch

from bugnaldo import fast_flow
from tests.test_batch import BatchFixture


class ChainTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.state = self.lab / "current.json"
        self.next_state = self.lab / "next.json"

    def command(self, op, *args, code=0):
        return self.cli(op, "--team", self.team, "--state", self.state, *args, code=code)

    def start(self, *args, code=0):
        return self.command(
            "orchestrate",
            "--task",
            "Corrigir saldo",
            "--scope",
            "a.py",
            "--accept",
            "Saldo igual a 2",
            *args,
            code=code,
        )

    def complete(self, ticket, name, *args, code=0):
        return self.command(
            "advance",
            "--ticket",
            ticket,
            "--instance",
            name,
            "--outcome",
            "passed",
            "--summary",
            "Resultado independente",
            "--evidence",
            "Conferência local",
            *args,
            code=code,
        )

    def final_ticket(self, *args):
        first = self.start(*args, "--reserve", "--brief", "--allow-edit")["reservation"]
        final = self.complete(first["ticket"], "autor", "--reserve", "--brief")["reservation"]
        return final["ticket"]

    def chain_args(self, *args):
        return (
            "--chain",
            "--chain-state",
            self.next_state,
            "--chain-task",
            "Atualizar relatório",
            "--chain-accept",
            "O relatório mostra o saldo",
            "--chain-scope",
            "b.py",
            *args,
        )

    def test_chain_finishes_all_steps_and_starts_a_fresh_state(self):
        ticket = self.final_ticket()
        result = self.complete(ticket, "tester", *self.chain_args(), "--compact")

        self.assertEqual(result["recorded"], "s2")
        self.assertEqual(result["next"]["action"], "review")
        self.assertFalse(result["next"]["verified"])
        self.assertEqual(result["chain"], {"state": str(self.next_state), "next": "dispatch"})
        self.assertNotIn("message", result["next"])
        old = json.loads(self.state.read_text())
        new = json.loads(self.next_state.read_text())
        self.assertTrue(all(row["status"] == "passed" for row in old["steps"].values()))
        self.assertEqual(new["request"]["task"], "Atualizar relatório")
        self.assertEqual(new["request"]["scope"], ["b.py"])
        self.assertTrue(all(row["status"] == "pending" for row in new["steps"].values()))

    def test_chain_rejects_overlapping_scopes_before_recording_final_report(self):
        ticket = self.final_ticket()
        result = self.complete(
            ticket,
            "tester",
            "--chain",
            "--chain-state",
            self.next_state,
            "--chain-task",
            "Outra tarefa",
            "--chain-accept",
            "Critério novo",
            "--chain-scope",
            "a.py",
            code=2,
        )

        self.assertIn("sobreposição", result["error"])
        state = json.loads(self.state.read_text())
        self.assertEqual(state["steps"]["s2"]["status"], "running")
        self.assertFalse(self.next_state.exists())

    def test_chain_requires_the_current_report_to_close_every_gate(self):
        reservation = self.start("--reserve", "--brief", "--allow-edit")["reservation"]
        result = self.complete(reservation["ticket"], "autor", *self.chain_args(), code=2)

        self.assertIn("gates", result["error"])
        state = json.loads(self.state.read_text())
        self.assertEqual(state["steps"]["s1"]["status"], "running")
        self.assertFalse(self.next_state.exists())

    def test_chain_does_not_silently_drop_task_policy_or_budget(self):
        ticket = self.final_ticket("--reserve-tokens", "10", "--token-budget", "100")
        result = self.complete(ticket, "tester", *self.chain_args(), code=2)

        self.assertIn("política ou o orçamento", result["error"])
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s2"]["status"], "running")
        self.assertFalse(self.next_state.exists())

    def test_explicitly_repeated_task_policy_and_budget_are_kept(self):
        ticket = self.final_ticket("--reserve-tokens", "10", "--token-budget", "100")
        result = self.complete(
            ticket,
            "tester",
            *self.chain_args("--chain-reserve-tokens", "10", "--chain-token-budget", "100"),
        )

        self.assertIn("chain", result)
        self.assertEqual(json.loads(self.next_state.read_text())["request"]["policy"]["token_budget"], 100)

    def test_partial_chain_failure_returns_saved_report_and_cannot_replay_ticket(self):
        ticket = self.final_ticket()
        original = fast_flow.run
        calls = 0

        def fail_second(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise ValueError("A gravação nova falhou.")
            return original(*args, **kwargs)

        with patch.object(fast_flow, "run", side_effect=fail_second):
            result = self.complete(ticket, "tester", *self.chain_args(), code=1)

        self.assertEqual(result["recorded"], "s2")
        self.assertEqual(result["chain_error"], "A gravação nova falhou.")
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s2"]["status"], "passed")
        self.assertFalse(self.next_state.exists())
        self.complete(ticket, "tester", *self.chain_args(), code=2)
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s2"]["status"], "passed")

    def test_chain_and_tester_plan_are_mutually_exclusive(self):
        ticket = self.final_ticket()
        result = self.complete(ticket, "tester", *self.chain_args("--tester-plan"), code=2)

        self.assertIn("--tester-plan", result["error"])
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s2"]["status"], "running")
