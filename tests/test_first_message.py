"""Caminho do cliente com fila na mensagem e transições por recibo privado."""

import contextlib
import io
import json
import stat
from unittest.mock import Mock, patch

from bugnaldo import preflight, workspace
from bugnaldo.cli import main
from tests.test_batch import BatchFixture, PASSED
from tests import test_preflight


class MessageTests(BatchFixture):
    job = test_preflight.PreflightTests.job
    ticket = test_preflight.PreflightTests.ticket

    def setUp(self):
        super().setUp()
        self.box = self.lab / "origem da fila"
        self.next_box = self.lab / "rodada 2"
        self.state = self.lab / "estado"
        self.send = Mock()

    def start(self, *, direct=True, **opts):
        return preflight.prepare_queue(
            [self.job(direct=direct)], outbox=self.box, allow_edit=True, on_message=self.send, **opts
        )

    def report(self, **opts):
        return {
            "outbox": str(self.box),
            "index": 0,
            "repo": str(self.repo),
            "team": str(self.team),
            "state": str(self.state),
            "instance": "executor",
            "result": dict(PASSED),
            **opts,
        }

    def advance(self, item, **opts):
        return preflight.advance_queue([item], outbox=self.next_box, on_message=self.send, **opts)

    def test_message_matches_approved_queue_and_hides_receipt(self):
        result = self.start(inline_direct=True)
        self.send.assert_called_once()
        body = self.send.call_args.args[0]
        source = self.box / result["message_file"]
        self.assertEqual(stat.S_IMODE(source.stat().st_mode), 0o600)
        self.assertEqual(body, source.read_text().strip())
        message = json.loads(body)
        self.assertIn("Fila preparada", message["guide"])
        queue = message["queue"]
        ready = workspace.read_json(self.box / "queue.json")
        self.assertEqual({"schema": 1, "command": "coordinate", **queue}, ready)
        self.assertEqual(queue["direct_packets"]["0"], workspace.read_json(self.box / "0.direct.json"))
        for key in [self.ticket(), str(self.state), str(self.box), 'ticket":']:
            self.assertNotIn(key, body)
        self.assertNotIn("Preservar", str(result))

    def test_default_message_no_source_or_team(self):
        self.start()
        raw = self.send.call_args.args[0]
        for term in ("Preservar ç", "saldo = 1", "a.py", str(self.team)):
            self.assertNotIn(term, raw)
        self.assertNotIn("direct_packets", json.loads(raw)["queue"])

    def test_no_delivery_on_zero_slots_or_rejected_callbacks(self):
        for options in ({"on_ready": self.send}, {"on_message": 1}):
            with self.assertRaises(ValueError):
                preflight.prepare_queue(
                    [self.job()], outbox=self.box, allow_edit=True, **{"on_message": self.send, **options}
                )
            self.assertFalse(self.box.exists())
        reply = self.start(direct=False, slots=0)
        self.assertFalse(reply["ready"])
        self.assertFalse((self.box / "message.json").exists())
        self.send.assert_not_called()

    def test_delivery_failure_is_not_retried(self):
        self.send.side_effect = RuntimeError("offline")
        with self.assertRaises(RuntimeError):
            self.start()
        self.send.assert_called_once()
        self.assertTrue((self.box / "message.json").is_file())
        self.assertEqual(self.ticket(), workspace.read_json(self.state)["steps"]["s1"]["ticket"])

    def test_write_failure_never_notifies(self):
        original = workspace.write_json

        def write(path, *args, **kwargs):
            if path.name == "message.json":
                raise OSError
            return original(path, *args, **kwargs)

        with (
            patch("bugnaldo.preflight.workspace.write_json", side_effect=write),
            self.assertRaises(ValueError),
        ):
            self.start()
        self.assertFalse((self.box / "queue.json").exists())
        self.send.assert_not_called()
        self.assertTrue(self.ticket())

    def test_edit_report_uses_local_ticket_and_never_replays(self):
        self.start()
        (self.repo / "a.py").write_text("saldo = 2\n")
        result = self.report(result={**PASSED, "evidence": ["--allow-edit"]})
        self.send.reset_mock()
        final = self.advance(result)
        self.assertFalse(final["ready"])
        self.assertFalse(final["verified"])
        self.assertEqual(final["review"], [0])
        self.send.assert_not_called()
        self.assertNotIn(self.ticket(), str(final))
        self.assertEqual(
            workspace.read_json(self.state)["steps"]["s1"]["result"]["evidence"], ["--allow-edit"]
        )
        with self.assertRaises(ValueError):
            preflight.advance_queue([result], outbox=self.lab / "repetido")
        self.assertFalse((self.lab / "repetido").exists())

    def test_invalid_report_never_consumes_reservation(self):
        self.start()
        before = self.state.read_bytes()
        for overrides in [
            {"index": True},
            {"index": -1},
            {"ticket": self.ticket()},
            {"index": 32},
            {"result": {**PASSED, "tests": [["echo"]]}},
            {"result": {**PASSED, "evidence": []}},
            {"result": None},
            {"tests": [["python3", "-V"]]},
            {"edit_files": ["a.py"]},
            {"instance": ""},
            {"usage_session": True},
            {"qa_tests": [["node"]]},
            {"repo": str(self.lab)},
            {"tests": "bad"},
        ]:
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.advance(self.report(**overrides))
            self.assertEqual(before, self.state.read_bytes())
            self.assertFalse(self.next_box.exists())

    def test_duplicate_operation_rejected_before_first_write(self):
        self.start()
        before = self.state.read_bytes()
        with self.assertRaises(ValueError):
            preflight.advance_queue([self.report(), self.report()], outbox=self.next_box)
        self.assertEqual(before, self.state.read_bytes())

    def test_failed_report_preserved_without_next_dispatch(self):
        self.start()
        self.send.reset_mock()
        result = self.advance(self.report(result={"outcome": "failed", "summary": "Falhou"}))
        self.assertFalse(result["ready"])
        self.assertEqual(result["next"], "stop")
        self.assertEqual(workspace.read_json(self.state)["steps"]["s1"]["status"], "failed")
        self.send.assert_not_called()

    def test_normal_report_reserves_next_independent_step(self):
        job = self.job(direct=False)
        job[job.index("low")] = "normal"
        preflight.prepare_queue([job], outbox=self.box, allow_edit=True)
        (self.repo / "a.py").write_text("saldo = 2\n")
        result = self.advance(self.report())
        self.assertTrue(result["ready"], result)
        self.assertNotIn(self.ticket(), str(self.send.call_args))
        first = json.loads(self.send.call_args.args[0])["queue"]["items"][0]
        self.assertEqual((first["role"], first["code_access"]), ("tester", "read-only"))
        self.assertEqual(first["ref"], "0.worker.json")
        self.assertEqual(first["project"], workspace.project_id(self.repo))
        self.assertEqual(workspace.read_json(self.next_box / first["ref"])["role"], "tester")
        self.assertNotEqual(
            self.ticket(), workspace.read_json(self.next_box / "0.json")["reservation"]["ticket"]
        )

    def test_cli_does_not_expose_message_or_report(self):
        base = ["coordinate", "--json", "--prepare", "--first-message", "--outbox"]
        for args, item in [
            ([*base, str(self.box), "--inline-direct", "--allow-edit"], {"operations": [self.job()]}),
            ([*base, str(self.next_box), "--reports"], {"reports": [self.report()]}),
        ]:
            output = io.StringIO()
            with patch("sys.stdin", io.StringIO(json.dumps(item))), contextlib.redirect_stdout(output):
                rc = main(args)
            self.assertEqual(rc, 0, output.getvalue())
            result = json.loads(output.getvalue())
            self.assertEqual(result["ready"], "operations" in item)
            self.assertNotIn(self.ticket(), output.getvalue())
            self.assertNotIn("Preservar", output.getvalue())
            self.assertNotIn("evidence", output.getvalue())

    def test_reports_and_first_message_require_explicit_preparation(self):
        for opt in ("--reports", "--first-message"):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["coordinate", "--json", opt]), 2)
