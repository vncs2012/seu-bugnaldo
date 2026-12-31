"""Preparação local, entrega ao cliente autorizado e recuperação sem repetir trabalho."""

import contextlib
import io
import json
import stat
from unittest.mock import Mock, patch

from bugnaldo import preflight, workspace
from bugnaldo.cli import main
from tests.test_batch import BatchFixture


class PreflightTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.box = self.lab / "saída"
        self.state = self.lab / "estado"
        self.notify = Mock()

    def job(self, *, direct=True):
        task = [
            "orchestrate",
            "--repo",
            str(self.repo),
            "--team",
            str(self.team),
            "--state",
            str(self.state),
            "--task",
            "Ajustar exibição",
            "--accept",
            "Preservar ç",
            "--mode",
            "auto",
            "--risk",
            "low",
            "--scope",
            "a.py",
            "--reserve",
            "--brief",
            "--file",
            "a.py",
            "--allow-edit",
        ]
        return task + ["--direct"] if direct else task

    def prepare(self, **options):
        return preflight.prepare_queue(
            [self.job(**(options.pop("job", {})))],
            outbox=self.box,
            allow_edit=True,
            on_ready=self.notify,
            **options,
        )

    def test_ready_callback_observes_only_complete_private_file(self):
        def consume(path):
            self.assertEqual(path, self.box / "queue.json")
            self.assertTrue((self.box / "0.direct.json").is_file())
            self.assertTrue((self.box / "0.packet.json").is_file())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.box.stat().st_mode), 0o700)
            self.assertEqual(len(path.read_text().splitlines()), 1)
            data = json.loads(path.read_text())
            self.assertEqual(data["direct"], [0])
            self.assertFalse(data["verified"])
            self.assertEqual(
                data["direct_packets"]["0"], json.loads((self.box / "0.direct.json").read_text())
            )
            self.assertNotIn(self.ticket(), str(data))

        self.notify.side_effect = consume
        result = self.prepare(inline_direct=True, slots=0)
        self.notify.assert_called_once_with(self.box / "queue.json")
        self.assertTrue(result["ready"])
        self.assertEqual(result["next"], "direct")
        for item in [self.ticket(), "a.py", "Preservar", "direct_packets", "estado"]:
            self.assertNotIn(item, str(result))

    def ticket(self):
        return json.loads((self.box / "0.json").read_text())["reservation"]["ticket"]

    def test_command_writes_only_a_summary_to_stdout(self):
        stdin = json.dumps({"operations": [self.job()]})
        stdout = io.StringIO()
        with patch("sys.stdin", io.StringIO(stdin)), contextlib.redirect_stdout(stdout):
            rc = main(["coordinate", "--json", "--prepare", "--allow-edit", "--outbox", str(self.box)])
        self.assertEqual(rc, 0)
        summary = json.loads(stdout.getvalue())
        self.assertTrue(summary["ready"])
        self.assertFalse(summary["verified"])
        self.assertNotIn(self.ticket(), stdout.getvalue())
        queue = json.loads((self.box / summary["ready_file"]).read_text())
        self.assertNotIn("direct_packets", queue)
        self.assertNotIn("a.py", stdout.getvalue())
        self.assertTrue((self.box / "0.direct.json").exists())

    def test_worker_uses_private_packet_and_no_inline_delegation(self):
        result = self.prepare(job={"direct": False}, inline_direct=True)
        data = json.loads((self.box / "queue.json").read_text())
        self.assertEqual(data["start"], [0])
        self.assertNotIn("direct_packets", data)
        self.assertNotIn(self.ticket(), str(data))
        self.assertNotIn("a.py", str(data))
        self.assertEqual(result["next"], "dispatch")
        self.notify.assert_called_once()

    def test_worker_reference_is_tied_to_project_and_private_file(self):
        self.prepare(job={"direct": False})
        item = workspace.read_json(self.box / "queue.json")["items"][0]
        self.assertEqual(item["project"], workspace.project_id(self.repo))
        self.assertEqual(item["ref"], "0.worker.json")
        self.assertNotIn(str(self.box), str(item))

    def test_readiness_rejects_modified_worker_file_and_never_replays(self):
        original = preflight._current

        def change(op, res):
            path = self.box / "0.worker.json"
            content = workspace.read_json(path)
            content["scope"] = ["other.py"]
            path.write_text(json.dumps(content))
            return original(op, res)

        with patch("bugnaldo.preflight._current", side_effect=change):
            with self.assertRaisesRegex(ValueError, "sem repetir"):
                self.prepare(job={"direct": False})
        self.assertFalse((self.box / "queue.json").exists())
        self.assertEqual(self.ticket(), workspace.read_json(self.state)["steps"]["s1"]["ticket"])
        self.notify.assert_not_called()

    def test_python_opt_out_preserves_old_format(self):
        self.prepare(job={"direct": False}, worker_briefs=False)
        self.assertFalse((self.box / "0.worker.json").exists())
        self.assertNotIn("ref", workspace.read_json(self.box / "queue.json")["items"][0])

    def test_no_slots_no_callback_on_queued_work(self):
        result = self.prepare(job={"direct": False}, slots=0)
        self.assertFalse(result["ready"])
        self.assertEqual(result["next"], "wait")
        self.notify.assert_not_called()
        self.assertFalse((self.box / "queue.json").exists())
        self.assertEqual(self.ticket(), json.loads(self.state.read_text())["steps"]["s1"]["ticket"])

    def test_missing_outbox_fails_before_reserving(self):
        with (
            patch("sys.stdin", io.StringIO(json.dumps({"operations": [self.job()]}))),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(main(["coordinate", "--json", "--prepare", "--allow-edit"]), 2)
        self.assertFalse(self.state.exists())

    def test_unsafe_permissions_and_callback_type_rejected_before_state_changes(self):
        for options in (
            {"allow_edit": False},
            {"allow_edit": "false"},
            {"allow_tests": 1},
            {"inline_direct": 1},
            {"worker_briefs": 1},
            {"slots": True},
            {"slots": 4},
            {"on_ready": "execute"},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                preflight.prepare_queue([self.job()], outbox=self.box, **options)
            self.assertFalse(self.state.exists())
            self.assertFalse(self.box.exists())

    def test_changed_editable_revision_never_reaches_coordinator(self):
        original = preflight._current

        def change(op, res):
            (self.repo / "a.py").write_text("saldo = 300\n")
            return original(op, res)

        with patch("bugnaldo.preflight._current", side_effect=change):
            reply = self.prepare()
        self.assertEqual(reply["failed"], [0])
        self.assertEqual(reply["next"], "stop")
        self.assertFalse((self.box / "queue.json").exists())
        self.notify.assert_not_called()
        self.assertIn("300", (self.repo / "a.py").read_text())

    def test_reservation_error_cannot_notify_client(self):
        task = self.job()
        task[task.index("--file") + 1] = "b.py"
        result = preflight.prepare_queue([task], outbox=self.box, allow_edit=True, on_ready=self.notify)
        self.assertEqual(result["failed"], [0])
        self.assertFalse(result["ready"])
        self.notify.assert_not_called()
        self.assertTrue((self.box / "0.json").exists())
        self.assertFalse((self.box / "queue.json").exists())

    def test_one_notification_even_when_client_fails(self):
        self.notify.side_effect = RuntimeError("cliente indisponível")
        with self.assertRaisesRegex(RuntimeError, "indisponível"):
            self.prepare()
        with self.assertRaises((OSError, ValueError)):
            self.prepare()
        self.notify.assert_called_once()
        self.assertEqual(self.ticket(), json.loads(self.state.read_text())["steps"]["s1"]["ticket"])
        self.assertTrue((self.box / "queue.json").exists())

    def test_final_write_failure_preserves_receipt(self):
        write = workspace.write_json

        def limited(path, data, **opts):
            if path.name == "queue.json":
                raise OSError
            write(path, data, **opts)

        with patch("bugnaldo.preflight.workspace.write_json", side_effect=limited):
            with self.assertRaisesRegex(ValueError, "sem repetir"):
                self.prepare()
        self.notify.assert_not_called()
        self.assertFalse((self.box / "queue.json").exists())
        self.assertEqual(self.ticket(), json.loads(self.state.read_text())["steps"]["s1"]["ticket"])

    def test_stop_wait_review_and_partial_failure_never_open_queue(self):
        base = {"start": [], "direct": [], "queue": [], "items": [], "review": [], "failed": []}
        for action in ("wait", "review", "reserve"):
            reply = preflight.finish(self.box, {**base, "next": action}, [], [])
            self.assertFalse(reply["ready"])
            self.assertEqual(reply["next"], action)
        for failed in ([], [1]):
            result = preflight.finish(
                self.box,
                {
                    **base,
                    "next": "dispatch",
                    "start": [0],
                    "items": [{"action": "stop", "index": 1}],
                    "failed": failed,
                },
                [],
                [],
            )
            self.assertEqual(result["next"], "stop")
            self.assertFalse(result["ready"])
            self.assertEqual(result["blocked"], [1])
        self.assertFalse(self.box.exists())
