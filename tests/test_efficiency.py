"""Contadores parciais, contexto, retrabalho e importação explícita de sessão."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bugnaldo import efficiency
from bugnaldo.cli import main
from bugnaldo.workspace import project_id

_ID = "00000000-1234-4567-8910-000000000000"
_OTHER_ID = "00000000-1234-4567-8910-000000000001"
_COUNTS = {"input_tokens": 120, "cached_input_tokens": 30, "output_tokens": 10, "reasoning_output_tokens": 4}
_PRIVADO = "conteúdo particular fora do diagnóstico"


def _attempt(role, status, counts=None, **metrics):
    metrics["role"] = role
    if counts is not None:
        metrics.update(usage=counts, origin="codex-exec")
    return {"status": status, "metrics": metrics, "result": {"summary": _PRIVADO}}


def _meta(session_id=_ID, **extra):
    return {"type": "session_meta", "payload": {"id": session_id, "instructions": _PRIVADO, **extra}}


def _event(counts):
    info = (
        None if counts is None else {"total_token_usage": counts, "last_token_usage": {"input_tokens": 999}}
    )
    return {"type": "event_msg", "payload": {"type": "token_count", "info": info}}


class EfficiencyTests(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.lab / "repo"
        self.repo.mkdir()
        self.home = self.lab / "codex"
        self.state = {
            "type": "bugnaldo-run-v1",
            "project": project_id(self.repo),
            "history": [
                {"id": "s1", **_attempt("dev", "failed", _COUNTS, context_bytes=250)},
                {"id": "s3", **_attempt("qa", "running", context_bytes=350)},
            ],
            "steps": {
                "s1": _attempt(
                    "dev",
                    "passed",
                    {"input_tokens": 80, "output_tokens": 5},
                    context_bytes=140,
                    optimization={
                        "selection": "focused",
                        "reason": "smaller",
                        "full_bytes": 230,
                        "focused_bytes": 140,
                    },
                ),
                "s2": _attempt("tester", "passed", {"input_tokens": 0, "cached_input_tokens": 0}),
                "s3": {"status": "pending"},
            },
        }

    def test_reports_groups_coverage_context_and_excludes_pending_retries(self):
        result = efficiency.summary(self.state, self.repo, overhead=_COUNTS)
        total = result["total"]
        self.assertEqual(total["attempts"], 4)
        self.assertEqual(total["measured_attempts"], 2)
        self.assertEqual(total["observed_tokens"], 215)
        self.assertIsNone(total["totals"]["total_tokens"])
        self.assertEqual(total["cache"]["percent"], 25)
        self.assertEqual(total["cache"]["measured_attempts"], 2)
        self.assertEqual(total["context"]["observed_context_bytes"], 740)
        self.assertEqual(total["context"]["observed_focused_savings_bytes"], 90)
        self.assertEqual(result["rework"]["attempts"], 1)
        self.assertEqual(result["rework"]["observed_tokens"], 85)
        self.assertEqual([row["role"] for row in result["agents"]], ["dev", "qa", "tester"])
        self.assertIsNone(result["agents"][2]["cache"]["percent"])
        self.assertEqual(result["coordinator_overhead"]["usage"], _COUNTS)
        end_to_end = result["end_to_end"]
        self.assertEqual(end_to_end["coverage"], "partial")
        self.assertEqual((end_to_end["measured_attempts"], end_to_end["attempts"]), (3, 5))
        self.assertEqual(end_to_end["observed_tokens"], 345)
        self.assertIsNone(end_to_end["totals"]["total_tokens"])
        self.assertIsNone(end_to_end["participation"]["coordinator_percent"])
        self.assertTrue(result["recommendations"])
        self.assertNotIn(_PRIVADO, str(result))

    def test_end_to_end_splits_input_and_reports_complete_participation(self):
        self.state.update(
            history=[],
            steps={
                "s1": _attempt(
                    "dev", "passed", {"input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 20}
                ),
                "s2": _attempt(
                    "qa", "passed", {"input_tokens": 50, "cached_input_tokens": 10, "output_tokens": 30}
                ),
            },
        )
        coordinator = {"input_tokens": 40, "cached_input_tokens": 20, "output_tokens": 10}
        result = efficiency.summary(self.state, self.repo, overhead=coordinator)
        end_to_end = result["end_to_end"]
        self.assertEqual(end_to_end["coverage"], "complete")
        self.assertEqual(
            end_to_end["totals"],
            {
                "input_tokens": 190,
                "cached_input_tokens": 70,
                "uncached_input_tokens": 120,
                "output_tokens": 60,
                "total_tokens": 250,
            },
        )
        self.assertEqual(end_to_end["participation"]["coordinator_percent"], 20.0)
        self.assertEqual(end_to_end["participation"]["agents_percent"], 80.0)
        self.assertEqual([item["percent"] for item in end_to_end["participation"]["roles"]], [48.0, 32.0])

    def test_coordinator_dominance_gets_actionable_recommendation(self):
        self.state.update(
            history=[],
            steps={
                "s1": _attempt(
                    "dev", "passed", {"input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 10}
                )
            },
        )
        result = efficiency.summary(
            self.state,
            self.repo,
            overhead={"input_tokens": 500, "cached_input_tokens": 100, "output_tokens": 50},
        )
        self.assertEqual(result["end_to_end"]["participation"]["coordinator_percent"], 83.33)
        self.assertTrue(
            any("Concentre critérios, estado e decisões" in item for item in result["recommendations"])
        )

    def test_run_imports_only_the_requested_coordinator_session_and_rejects_duplicates(self):
        state_path = self.lab / "run.json"
        state_path.write_text(json.dumps(self.state))
        session = self.lab / "coordinator.jsonl"
        session.write_text("\n".join(json.dumps(event) for event in (_meta(), _event(_COUNTS))) + "\n")
        args = SimpleNamespace(
            state=state_path,
            overhead=None,
            overhead_session=session,
            overhead_id=_ID,
        )
        result = efficiency.run(args, self.repo, self.home)
        self.assertEqual(result["coordinator_overhead"]["origin"], "session-export")
        self.assertEqual(result["coordinator_overhead"]["session_id"], _ID)

        self.state["steps"]["s1"]["instance"] = _ID
        state_path.write_text(json.dumps(self.state))
        with self.assertRaisesRegex(ValueError, "diferente das instâncias"):
            efficiency.run(args, self.repo, self.home)

    def test_overhead_session_requires_id_and_excludes_overhead_file(self):
        state_path = self.lab / "run.json"
        state_path.write_text(json.dumps(self.state))
        session = self.lab / "coordinator.jsonl"
        session.write_text("\n".join(json.dumps(event) for event in (_meta(), _event(_COUNTS))) + "\n")
        with self.assertRaisesRegex(ValueError, "juntos"):
            efficiency.run(
                SimpleNamespace(state=state_path, overhead=None, overhead_session=session),
                self.repo,
                self.home,
            )
        with self.assertRaisesRegex(ValueError, "não os dois"):
            efficiency.run(
                SimpleNamespace(
                    state=state_path, overhead=session, overhead_session=session, overhead_id=_ID
                ),
                self.repo,
                self.home,
            )

    def test_empty_run_and_unavailable_overhead(self):
        self.state.update(history=[], steps={"s1": {"status": "pending"}})
        result = efficiency.summary(self.state, self.repo)
        self.assertEqual(result["agents"], [])
        self.assertEqual(result["total"]["coverage"], "unavailable")
        self.assertIsNone(result["total"]["cache"]["input_tokens"])
        self.assertIsNone(result["coordinator_overhead"])
        self.assertEqual(result["recommendations"], [])

    def test_run_uses_explicit_external_files_and_strict_counts(self):
        state_path = self.lab / "run.json"
        original = json.dumps(self.state)
        state_path.write_text(original)
        overhead = self.lab / "overhead.json"
        overhead.write_text(json.dumps(_COUNTS))
        args = SimpleNamespace(state=state_path, overhead=overhead)
        self.assertEqual(efficiency.run(args, self.repo, self.home)["coordinator_overhead"]["usage"], _COUNTS)
        self.assertEqual(state_path.read_text(), original)
        for invalid in (
            {"input_tokens": True},
            {"input_tokens": 2, "cached_input_tokens": 3},
            {"log": _PRIVADO},
        ):
            overhead.write_text(json.dumps(invalid))
            with self.assertRaises(ValueError) as caught:
                efficiency.run(args, self.repo, self.home)
            self.assertNotIn(_PRIVADO, str(caught.exception))
        with self.assertRaisesRegex(ValueError, "deste checkout"):
            other = self.lab / "other"
            other.mkdir()
            efficiency.summary(self.state, other)

    def test_cli_runs_without_team_or_catalog(self):
        state_path = self.lab / "run.json"
        state_path.write_text(json.dumps(self.state))
        args = ["optimize", "--state", str(state_path), "--repo", str(self.repo)]
        for mode in ([], ["--json"]):
            with self.subTest(mode=mode):
                stdout = io.StringIO()
                with contextlib.redirect_stdout(stdout):
                    code = main([*args, *mode])
                self.assertEqual(code, 0)
                self.assertNotIn(_PRIVADO, stdout.getvalue())
                if mode:
                    data = json.loads(stdout.getvalue())
                    self.assertEqual(data["command"], "optimize")
                    self.assertEqual(data["rework"]["attempts"], 1)
                else:
                    self.assertIn("Papel dev", stdout.getvalue())
                    self.assertIn("25.00%", stdout.getvalue())


class SessionUsageTests(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.lab / "session.jsonl"

    def write(self, *events):
        self.file.write_text("\n".join(json.dumps(event) for event in events) + "\n")

    def test_uses_latest_cumulative_count_without_retaining_contents(self):
        self.write(
            _meta(),
            _event({"input_tokens": 50, "output_tokens": 2}),
            {"type": "response_item", "payload": {"usage": {"input_tokens": 999}, "detail": _PRIVADO}},
            _event({**_COUNTS, "total_tokens": 8000}),
            _event(_COUNTS),
            _event(None),
        )
        self.assertEqual(efficiency.session_usage(self.file, _ID), _COUNTS)
        self.assertNotIn(_PRIVADO, str(efficiency.session_usage(self.file, _ID)))

    def test_rejects_wrong_id_mixed_history_and_regressing_totals(self):
        samples = [
            (_meta(_OTHER_ID), _event(_COUNTS)),
            (_event(_COUNTS), _meta()),
            (_meta(forked_from_id=_OTHER_ID), _event(_COUNTS)),
            (_meta(), _event(_COUNTS), _meta(_OTHER_ID)),
            (_meta(), _event(_COUNTS), _event({**_COUNTS, "input_tokens": 40})),
            (_meta(), _event(None)),
            (_meta(), _event({**_COUNTS, "output_tokens": False})),
            (_meta(), _event({**_COUNTS, "cached_input_tokens": 999})),
        ]
        for index, events in enumerate(samples):
            with self.subTest(index=index):
                self.write(*events)
                with self.assertRaises(ValueError) as caught:
                    efficiency.session_usage(self.file, _ID)
                self.assertNotIn(_PRIVADO, str(caught.exception))
        with self.assertRaisesRegex(ValueError, "UUID"):
            efficiency.session_usage(self.file, _PRIVADO)

    def test_rejects_malformed_json_duplicate_fields_oversize_and_links(self):
        self.write(_meta(), _event(_COUNTS))
        linked = self.lab / "linked.jsonl"
        linked.symlink_to(self.file)
        with self.assertRaises(ValueError):
            efficiency.session_usage(linked, _ID)
        nested = self.lab / "nested"
        nested.symlink_to(self.lab, target_is_directory=True)
        with self.assertRaises(ValueError):
            efficiency.session_usage(nested / self.file.name, _ID)
        with patch.object(efficiency, "_MAX_SESSION_LINE", 40), self.assertRaisesRegex(ValueError, "8 MiB"):
            efficiency.session_usage(self.file, _ID)
        for bad_line in ('{"type":', '{"type":"one","type":"two"}'):
            self.write(_meta(), _event(_COUNTS))
            with self.file.open("a") as stream:
                stream.write(bad_line)
            with self.assertRaisesRegex(ValueError, "JSONL"):
                efficiency.session_usage(self.file, _ID)

    def test_zero_counts_are_measured(self):
        counts = {"input_tokens": 0, "output_tokens": 0}
        self.write(_meta(), _event(counts))
        self.assertEqual(efficiency.session_usage(self.file, _ID), counts)
