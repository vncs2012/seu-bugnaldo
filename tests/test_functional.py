"""A prova funcional não substitui o tester nem aprova a entrega."""

import json
import sys
from copy import deepcopy

from bugnaldo import agenda
from tests.test_batch import BatchFixture


def command(expected, name="Fluxo"):
    program = f"""import unittest, a
class {name}(unittest.TestCase):
    def test_saldo(self): self.assertEqual(a.saldo, {expected})
unittest.main(argv=['fixture','-q'])
"""
    return json.dumps([sys.executable, "-B", "-c", program])


class FunctionalTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.state = self.lab / "exec"
        self.shared = ["--team", self.team, "--state", self.state, "--compact"]

    def request(self, task="Corrigir frontend do estoque", mode="auto", path="a.py"):
        return [
            "--mode",
            mode,
            "--adaptive-qa",
            "--task",
            task,
            "--accept",
            "Saldo igual a 2",
            "--scope",
            path,
        ]

    def start(self, **kw):
        return self.cli(
            "orchestrate", *self.shared, *self.request(**kw), "--reserve", "--brief", "--allow-edit"
        )

    def record(self, job, *args, code=0, outcome="passed", who=None):
        return self.cli(
            "advance",
            *self.shared,
            "--ticket",
            job["reservation"]["ticket"],
            "--instance",
            who or job["reservation"]["packet"]["role"],
            "--outcome",
            outcome,
            "--summary",
            "Conferido",
            "--evidence",
            "Teste de saldo",
            *args,
            code=code,
        )

    def dev(self, functional=None):
        dev = self.start()
        self.assertEqual(dev["reservation"]["packet"]["role"], "dev")
        (self.repo / "a.py").write_text("saldo = 2\n")
        extra = [] if functional is None else ["--qa-test", functional]
        return self.record(
            dev, "--reserve", "--brief", "--tester-plan", "--review-test", command(2, "Tecnico"), *extra
        )

    def test_local_proof_follows_independent_tester_and_stays_reported(self):
        plan = self.cli("plan", "--team", self.team, *self.request())
        self.assertEqual([s.get("phase") for s in plan["steps"]], [None, None, "conditional"])
        tester = self.dev(command(2))
        self.assertEqual(tester["decision"]["qa"], "covered")
        self.assertNotIn("class Fluxo", self.state.read_text())
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s3"]["status"], "pending")
        self.record(tester, who="dev", code=2)
        end = self.record(tester)
        self.assertEqual(end["decision"]["qa"], "local")
        self.assertEqual(end["decision"]["action"], "review")
        status = self.cli("run", "status", *self.shared[:-1], "--details")
        self.assertEqual(status["status"], "reported")
        self.assertFalse(status["verified"])
        usage = self.cli("usage", "--state", self.state)
        self.assertEqual(usage["attempts"], 2)
        self.assertEqual(usage["local_qa"], ["s3"])
        raw = json.loads(self.state.read_text())
        raw["steps"]["s2"]["functional"]["revision"] = "errada"
        self.state.write_text(json.dumps(raw))
        self.cli("run", "status", *self.shared[:-1], code=2)

    def test_missing_or_inconclusive_tests_request_an_independent_qa(self):
        for i, cmd in enumerate((None, command("a.saldo"), json.dumps([sys.executable, "-c", "pass"]))):
            self.state = self.lab / f"estado{i}"
            self.shared[3] = self.state
            tester = self.dev(cmd)
            answer = self.record(tester, "--reserve", "--brief")
            packet = answer["reservation"]["packet"]
            self.assertEqual(packet["role"], "qa")
            self.assertEqual(packet["context"]["checklist"], ["Saldo igual a 2"])
            self.record(answer, who="tester", code=2)
            self.assertEqual(self.record(answer)["decision"]["action"], "review")

    def test_failed_candidate_never_gets_local_pass(self):
        tester = self.dev(command(3))
        self.assertEqual(tester["decision"]["qa"], "failed")
        self.record(tester, code=2)
        self.assertEqual(self.record(tester, outcome="failed")["decision"]["action"], "stop")

    def test_drift_invalidates_coverage(self):
        tester = self.dev(command(2))
        (self.repo / "a.py").write_text("saldo = 3\n")
        self.record(tester, code=2)
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s3"]["status"], "pending")

    def test_no_implicit_permission_or_duplicate_test(self):
        dev = self.start()
        for args in (
            ["--qa-test", command(2)],
            ["--tester-plan", "--review-test", command(2), "--qa-test", command(2)],
        ):
            self.record(dev, "--reserve", "--brief", *args, code=2)
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s1"]["status"], "running")

    def test_no_reduction_for_required_qa_or_complex_cases(self):
        for text in ("pagamento", "layout", "visual", "acessibilidade", "concorrência", "QA independente"):
            plan = self.cli("plan", "--team", self.team, *self.request(task="Corrigir frontend de " + text))
            self.assertEqual(plan["steps"][0]["phase"], "preparation")
        self.cli("plan", "--team", self.team, *self.request(mode="economic"), code=2)
        data = json.loads(self.team.read_text())
        data["required"] = ["qa"]
        self.team.write_text(json.dumps(data))
        self.assertEqual(self.start()["reservation"]["packet"]["role"], "qa")

    def test_priority_and_zero_slots_preserve_jobs_and_exceptions(self):
        def job(risk, access):
            return {
                "risk": risk,
                "decision": {"action": "delegate"},
                "reservation": {"packet": {"role": "qa", "code_access": access, "context": {}}},
            }

        jobs = [
            job("normal", "read-only"),
            job("normal", "scoped-edit"),
            job("high", "read-only"),
            {"decision": {"action": "review"}},
            {"error": "falha"},
        ]
        out = agenda.build(jobs, 1, [4], prioritize_work=True, selective=True)
        self.assertEqual((out["start"], out["queue"]), ([2], [1, 0]))
        self.assertEqual([i["index"] for i in out["items"]], [0, 1, 2, 4])
        self.assertEqual(out["failed"], [4])
        self.assertEqual(out["review"], [3])
        self.assertEqual(agenda.build(jobs[:-1], 0, [])["next"], "review")
        busy = agenda.build(jobs[:3], 0, [], prioritize_work=True)
        self.assertEqual((busy["next"], busy["start"], busy["queue"]), ("wait", [], [2, 1, 0]))

    def test_selective_projection_preserves_mandatory_content(self):
        dev = self.start()["reservation"]["packet"]
        original = deepcopy(dev)
        short = agenda.direct_view(dev)
        self.assertEqual(dev, original)
        for key in ("scope", "revision", "code_access", "role", "responsibility"):
            self.assertEqual(dev[key], short[key])
        for key in ("objective", "rules", "acceptance", "instructions", "mission", "sources"):
            if dev["context"].get(key):
                self.assertEqual(short["context"][key], dev["context"][key])
        self.assertLess(len(json.dumps(short)), len(json.dumps(dev)))

    def test_custom_qa_is_preserved(self):
        data = json.loads(self.team.read_text())
        next(role for role in data["roles"] if role["id"] == "qa")["instructions"].append("Validar no totem.")
        self.team.write_text(json.dumps(data))
        self.assertEqual(self.start()["reservation"]["packet"]["role"], "qa")

    def test_criteria_require_individual_commands_and_preserve_recorded_dev(self):
        dev = self.cli(
            "orchestrate",
            *self.shared,
            *self.request(),
            "--accept",
            "Exibir saldo",
            "--reserve",
            "--brief",
            "--allow-edit",
        )
        (self.repo / "a.py").write_text("saldo = 2\n")
        reply = self.record(
            dev,
            "--reserve",
            "--brief",
            "--tester-plan",
            "--review-test",
            command(2, "Tecnico"),
            "--qa-test",
            command(2),
            code=1,
        )
        self.assertEqual(reply["recorded"], "s1")
        self.assertIn("critério", reply["reservation_error"])
        state = json.loads(self.state.read_text())
        self.assertEqual([row["status"] for row in state["steps"].values()], ["passed", "pending", "pending"])

    def test_reuse_never_counts_on_a_retried_tester(self):
        tester = self.dev(command(2))
        self.record(tester, outcome="blocked")
        args = self.shared[:-1]
        self.cli("run", "retry", *args, "--step", "s2")
        retry = self.cli("run", "dispatch", *args, "--step", "s2", "--brief")
        reply = self.record({"reservation": retry}, "--reserve", "--brief", who="outra-instancia")
        self.assertEqual(reply["reservation"]["packet"]["role"], "qa")

    def test_selective_outbox_preserves_ticket_and_full_packet(self):
        import io
        import contextlib
        from unittest.mock import patch
        from bugnaldo.cli import main

        flags = [
            "orchestrate",
            "--repo",
            str(self.repo),
            "--team",
            str(self.team),
            "--state",
            str(self.state),
            "--mode",
            "auto",
            "--risk",
            "low",
            "--task",
            "Ajustar precisão",
            "--accept",
            "Exibir 2",
            "--scope",
            "a.py",
            "--reserve",
            "--brief",
            "--allow-edit",
            "--direct",
            "--file",
            "a.py",
        ]
        directory = self.lab / "saída"
        buf = io.StringIO()
        with (
            patch("sys.stdin", io.StringIO(json.dumps({"operations": [flags]}))),
            contextlib.redirect_stdout(buf),
        ):
            rc = main(
                [
                    "coordinate",
                    "--json",
                    "--selective",
                    "--prioritize",
                    "--slots",
                    "0",
                    "--outbox",
                    str(directory),
                    "--allow-edit",
                ]
            )
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertEqual(json.loads(buf.getvalue())["direct"], [0])
        reservation = json.loads((directory / "0.json").read_text())["reservation"]
        packet = json.loads((directory / reservation["packet_file"]).read_text())
        short = json.loads((directory / reservation["direct_file"]).read_text())
        self.assertEqual(packet["context"]["files"], short["context"]["files"])
        self.assertNotIn(reservation["ticket"], buf.getvalue() + json.dumps(short))
        self.assertEqual(short, agenda.direct_view(packet))
