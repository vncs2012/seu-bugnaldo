"""Ações curtas do coordenador, com recibos e provas separados dos pacotes."""

import contextlib
import io
import json
import stat
from unittest.mock import patch

from bugnaldo import agenda
from bugnaldo.cli import main
from tests.test_batch import BatchFixture


class AgendaTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.state = self.lab / "estado"
        self.outbox = self.lab / "saida"

    def start(self, *, mode="auto", risk="low", direct=True, task="Ajustar apresentação", scope="a.py"):
        argv = [
            "orchestrate",
            "--team",
            self.team,
            "--state",
            self.state,
            "--task",
            task,
            "--accept",
            "Dois dígitos",
            "--scope",
            scope,
            "--mode",
            mode,
            "--risk",
            risk,
            "--reserve",
            "--brief",
            "--allow-edit",
        ]
        return [*argv, "--direct"] if direct else argv

    def test_direct_keeps_real_ticket_evidence_and_review(self):
        first = self.cli(*self.start(mode="economic"), "--compact")
        self.assertEqual(first["decision"]["action"], "direct")
        self.assertTrue(first["decision"]["self_test"])
        self.assertFalse(first["decision"]["approve"])
        claim = first["reservation"]
        self.assertEqual(claim["packet"]["scope"], ["a.py"])
        (self.repo / "a.py").write_text("saldo = 02.0\n")
        report = [
            "advance",
            "--state",
            self.state,
            "--team",
            self.team,
            "--ticket",
            claim["ticket"],
            "--instance",
            "coordenador",
            "--outcome",
            "passed",
            "--summary",
            "Testado",
        ]
        self.cli(*report, code=2)
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s1"]["status"], "running")
        done = self.cli(*report, "--evidence", "Duas casas exibidas")
        self.assertEqual(done["decision"]["action"], "review")
        self.assertFalse(done["next"]["verified"])
        self.cli(*report, "--evidence", "Não pode repetir", code=2)

    def test_auto_selects_direct_only_when_opted_in(self):
        first = self.cli(*self.start(direct=False))
        self.assertEqual(first["decision"]["action"], "delegate")
        self.state = self.lab / "segundo"
        self.assertEqual(self.cli(*self.start())["decision"]["action"], "direct")

    def test_normal_risk_mandatory_review_and_sensitive_scope_never_go_direct(self):
        for i, options in enumerate(
            (
                {"risk": "normal"},
                {"task": "Corrigir permissões de pagamento"},
                {"task": "Ajustar interface"},
                {"scope": "billing.py"},
                {"task": "Correção com revisão independente"},
            )
        ):
            with self.subTest(options=options):
                self.state = self.lab / f"exec{i}"
                self.assertNotEqual(self.cli(*self.start(**options))["decision"]["action"], "direct")
        self.state = self.lab / "restricted"
        self.cli(*self.start(scope="secrets.py"), code=2)
        self.assertFalse(self.state.exists())
        self.assertNotEqual(
            self.cli(*self.start(), "--token-budget", "6000", "--reserve-tokens", "500")["decision"][
                "action"
            ],
            "direct",
        )

    def test_no_implicit_permissions(self):
        for flag in ("--allow-edit", "--brief", "--reserve"):
            args = self.start()
            args.remove(flag)
            self.cli(*args, code=2)
            self.assertFalse(self.state.exists())
        self.cli(*self.start(mode="balanced"), code=2)
        self.assertFalse(self.state.exists())

    def group(self, *, code=0, directory=None, flags=("--allow-edit",), bad=False):
        item = list(map(str, [*self.start(), "--repo", self.repo]))
        if bad:
            item.extend(["--file", "outra.py"])
        text = json.dumps({"operations": [item]})
        buf = io.StringIO()
        with patch("sys.stdin", io.StringIO(text)), contextlib.redirect_stdout(buf):
            rc = main(
                ["coordinate", "--json", "--outbox", str(directory or self.outbox), "--slots", "2", *flags]
            )
        self.assertEqual(rc, code, buf.getvalue())
        return json.loads(buf.getvalue())

    def test_only_a_short_queue_reaches_stdout(self):
        data = self.group()
        self.assertEqual(data["next"], "direct")
        self.assertEqual(data["direct"], [0])
        self.assertFalse(data["verified"])
        receipt = json.loads((self.outbox / "0.json").read_text())
        res = receipt["reservation"]
        self.assertNotIn("packet", res)
        packet = json.loads((self.outbox / res["packet_file"]).read_text())
        self.assertEqual(packet["context"]["acceptance"], ["Dois dígitos"])
        self.assertNotIn(res["ticket"], json.dumps(packet))
        for text in [res["ticket"], "a.py", "Dois dígitos", "instructions", "context", "packet"]:
            self.assertNotIn(text, json.dumps(data, ensure_ascii=False))
        self.assertEqual(stat.S_IMODE(self.outbox.stat().st_mode), 0o700)
        for path in self.outbox.iterdir():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_reject_existing_nested_or_linked_outbox_before_start(self):
        self.outbox.mkdir()
        link = self.lab / "link"
        link.symlink_to(self.outbox, target_is_directory=True)
        for bad in (
            self.outbox,
            self.repo / "saida",
            self.state,
            link / "saida",
            self.lab / "home" / ".codex" / "saida",
        ):
            self.group(code=2, directory=bad)
            self.assertFalse(self.state.exists())
        self.group(code=2, flags=())
        self.assertFalse(self.state.exists())

    def test_reservation_failure_preserves_recovery_data(self):
        data = self.group(code=1, bad=True)
        self.assertEqual(data["failed"], [0])
        self.assertEqual(data["next"], "stop")
        self.assertIn("reservation_error", json.loads((self.outbox / "0.json").read_text()))
        self.assertTrue(self.state.exists())
        self.assertFalse((self.outbox / "0.packet.json").exists())

    def test_io_error_never_replays_or_exposes_a_ticket(self):
        from bugnaldo.workspace import write_json

        def fail_packet(path, data):
            if path.name.endswith(".packet.json"):
                raise OSError
            write_json(path, data)

        with patch("bugnaldo.agenda.write_json", side_effect=fail_packet):
            summary = self.group(code=1)
        self.assertEqual(summary["next"], "stop")
        self.assertEqual(summary["failed"], [0])
        ticket = json.loads((self.outbox / "0.json").read_text())["reservation"]["ticket"]
        self.assertNotIn(ticket, str(summary))
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s1"]["ticket"], ticket)

    def test_fill_slots_then_work_locally_and_wait_only_if_needed(self):
        def job(action, resume=False):
            return {
                "decision": {"action": action},
                "reservation": {
                    "resume_instance": "private" if resume else None,
                    "packet": {"role": "qa", "context": {}, "code_access": "read-only"},
                },
            }

        jobs = [job("direct"), job("delegate"), job("delegate", True), job("delegate")]
        queue = agenda.build(jobs, 2, [])
        self.assertEqual((queue["start"], queue["direct"], queue["queue"]), ([1, 2], [0], [3]))
        self.assertEqual(queue["items"][2]["action"], "resume")
        self.assertNotIn("private", str(queue))
        for action in ("review", "stop", "reserve", "wait"):
            result = agenda.build([job("wait"), job(action)], 2, [])
            self.assertEqual(result["next"], action)
        self.assertEqual(agenda.build([job("wait"), job("direct")], 1, [])["next"], "direct")
