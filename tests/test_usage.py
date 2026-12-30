"""Contabilização da CLI, inclusive tentativas falhas e retomadas antigas."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bugnaldo import codex_exec, usage
from bugnaldo.cli import main

COUNTS = {
    "input_tokens": 1200,
    "cached_input_tokens": 300,
    "output_tokens": 400,
    "reasoning_output_tokens": 30,
}
RESULT = {
    "outcome": "passed",
    "summary": "Conferido",
    "evidence": ["Comportamento esperado"],
    "usage": COUNTS,
}


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = shutil.copytree(Path(__file__).resolve().parents[1] / "examples/store", self.lab / "loja")
        self.enterContext(
            patch.dict(os.environ, {"HOME": str(self.lab), "CODEX_HOME": str(self.lab / ".codex")})
        )
        self.team = self.lab / "team.json"
        self.state = self.lab / "run.json"
        self.report = self.lab / "contadores.json"
        self.report.write_text(json.dumps(COUNTS))
        self.cli(
            "init",
            "--out",
            self.team,
            "--set",
            "business=Estoque",
            "--set",
            "rules=Atualizar saldo",
            "--set",
            "knowledge=docs/pedidos.md",
            "--set",
            "readers=dev",
            "--set",
            "reuse=independent",
            "--set",
            "mode=balanced",
            "--set",
            "required=-",
        )
        self.task = ("--task", "Corrigir cancelamento", "--accept", "Conferir a baixa")
        self.op("start", *self.task, "--scope", "estoque.py")

    def cli(self, *args, code=0):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = main([*map(str, args), "--repo", str(self.repo), "--json"])
        self.assertEqual(rc, code, out.getvalue())
        return json.loads(out.getvalue())

    def op(self, op, *args, code=0):
        return self.cli("run", op, "--state", self.state, "--team", self.team, *args, code=code)

    def read(self, *args, code=0):
        return self.cli("usage", "--state", self.state, *args, code=code)

    def confirm(self, claim, *args, name="development", code=0):
        return self.op(
            "report",
            "--ticket",
            claim["ticket"],
            "--instance",
            name,
            "--outcome",
            "passed",
            "--summary",
            "Tarefa feita",
            "--evidence",
            "Uma prova local privada",
            *args,
            code=code,
        )

    def test_counts_by_attempt_including_retries_and_subsets(self):
        self.assertIsNone(self.read()["totals"]["input_tokens"])
        error = codex_exec.CodexExecutionError("Sem resultado.", COUNTS)
        with patch.object(codex_exec, "execute", side_effect=[error, RESULT, RESULT]):
            self.op("codex", "--allow-edit", "--allow-exec", code=1)
            self.assertEqual(self.op("resume")["status"], "halted")
            self.op("retry", "--step", "s1")
            self.op("codex", "--allow-edit", "--allow-exec")
            self.op("codex", "--allow-exec")
        data = self.read("--details", "--rates", "2", "0.5", "4")
        self.assertEqual(data["coverage"], "complete")
        self.assertEqual(data["attempts"], 3)
        self.assertEqual(data["retries"], 1)
        self.assertEqual(data["totals"]["total_tokens"], 4800)
        self.assertEqual(data["totals"]["cached_input_tokens"], 900)
        self.assertEqual(data["totals"]["reasoning_output_tokens"], 90)
        self.assertAlmostEqual(float(data["estimated_cost"]), 0.01065)
        self.assertEqual(data["origins"], ["codex-exec"])
        self.assertEqual([r["role"] for r in data["details"]], ["dev", "dev", "tester"])
        self.assertEqual(data["totals"]["reads"], 2)
        self.assertGreater(data["totals"]["context_bytes"], 0)
        self.assertNotIn("Comportamento esperado", str(data))
        self.assertNotIn("ticket", str(data))

    def test_partial_and_missing_are_not_zero(self):
        first = self.op("dispatch", "--brief", "--allow-edit")
        self.confirm(first, "--usage-file", self.report)
        second = self.op("dispatch", "--brief")
        self.confirm(second, name="validation")
        data = self.read("--rates", "2", "0.5", "4")
        self.assertIsNone(data["totals"]["input_tokens"])
        self.assertEqual(data["observed_tokens"], 1600)
        self.assertIsNone(data["estimated_cost"])
        self.assertEqual(data["coverage"], "partial")
        self.assertEqual(data["origins"], ["client-reported"])
        self.assertNotIn("Uma prova local privada", str(data))
        self.assertEqual(self.op("resume")["retained"], ["s1", "s2"])

    def test_rejects_raw_logs_and_bad_counters_before_consuming_ticket(self):
        first = self.op("dispatch", "--brief", "--allow-edit")
        before = self.state.read_bytes()
        for sample in (
            {"output_tokens": False},
            {"input_tokens": -1},
            {"input_tokens": 2, "cached_input_tokens": 3},
            {"input_tokens": 1, "log": "não imprimir dados do cliente"},
            {},
        ):
            self.report.write_text(json.dumps(sample))
            data = self.confirm(first, "--usage-file", self.report, code=2)
            self.assertNotIn("não imprimir", str(data))
            self.assertEqual(self.state.read_bytes(), before)
        self.report.write_text('{"input_tokens":0,"output_tokens":0}')
        self.confirm(first, "--usage-file", self.report)
        self.assertEqual(self.read()["observed_tokens"], 0)
        self.assertIsNone(self.read("--rates", "1", "0", "2")["estimated_cost"])
        self.read("--rates", "NaN", "1", "1", code=2)

    def test_stale_codex_report_preserves_usage_and_blocks_evidence(self):
        def edit_wrong_file(*args, **kwargs):
            (self.repo / "unexpected.txt").write_text("Arquivo local")
            return RESULT

        with patch.object(codex_exec, "execute", side_effect=edit_wrong_file):
            self.op("codex", "--allow-exec", "--allow-edit", code=2)
        self.assertEqual(self.read()["totals"]["total_tokens"], 1600)
        resume = self.op("resume")
        self.assertEqual(resume["status"], "stale")
        self.assertFalse(resume["retained"])
        self.assertNotIn("Comportamento esperado", self.state.read_text())

    def test_legacy_state_reuses_completed_work_without_inventing_usage(self):
        self.confirm(self.op("dispatch", "--brief", "--allow-edit"))
        old = json.loads(self.state.read_text())
        old["steps"]["s1"].pop("metrics")
        self.state.write_text(json.dumps(old))
        resumed = self.op("resume")
        self.assertEqual(resumed["retained"], ["s1"])
        self.assertEqual(resumed["ready"], ["s2"])
        self.assertNotIn("Uma prova local privada", str(resumed))
        data = self.read("--details")
        self.assertEqual(data["coverage"], "unavailable")
        self.assertIsNone(data["totals"]["total_tokens"])
        self.assertIsNone(data["details"][0]["context_bytes"])
        other = self.lab / "outro"
        other.mkdir()
        with self.assertRaises(ValueError):
            usage.summary(old, other)

    def test_role_search_without_peeking_at_disallowed_notes(self):
        note = self.repo / "docs/pedidos.md"
        note.unlink()
        note.symlink_to(self.report)
        for role in ("dev", "tester"):
            result = self.cli("search", "--query", "saldo", "--team", self.team, "--role", role)
            self.assertEqual(result["incomplete"], role == "dev")
            self.assertFalse(result["sources"])
        self.op("dispatch", "--brief", "--allow-edit", "--focus", "saldo", code=2)

    def test_memory_recall_in_a_new_dispatch_and_invalidations(self):
        claim = self.op("dispatch", "--brief", "--allow-edit", "--focus", "cancelamento")
        self.assertIn("start_line", claim["packet"]["context"]["sources"][0])
        source = self.repo / "estoque.py"
        source.write_text("def cancelar(): pass")
        self.confirm(claim)
        proposal = self.lab / "proposta.json"
        store = self.lab / "memoria.json"
        self.cli(
            "memory",
            "propose",
            "--team",
            self.team,
            "--state",
            self.state,
            "--step",
            "s1",
            "--out",
            proposal,
            "--text",
            "No cancelamento confira o registro da baixa.",
        )
        self.cli("memory", "approve", "--team", self.team, "--proposal", proposal, "--store", store)
        self.state = self.lab / "tarefa2.json"
        self.op("start", *self.task, "--scope", "estoque.py")
        args = ("--focus", "cancelamento", "--memory", store)
        packet = self.op("dispatch", "--brief", "--allow-edit", *args)["packet"]
        self.assertEqual(len(packet["context"]["memory"]), 1)
        self.assertNotIn("Uma prova local privada", str(packet))
        self.assertNotIn("No cancelamento", self.state.read_text())
        self.assertLessEqual(
            len(json.dumps(packet["context"], separators=(",", ":"), ensure_ascii=False).encode()), 4000
        )

        def block(role):
            return self.cli("context", "--team", self.team, *self.task, "--role", role, *args)["block"]

        self.assertEqual(block("tester")["memory"], [])
        source.write_text("def cancelar(): return 42")
        self.assertEqual(block("dev")["memory_stale"], 1)
        self.assertFalse(block("dev")["memory"])

    def test_counter_needs_explicit_vocabulary_before_optional_import(self):
        with (
            patch.dict(os.environ, {"TIKTOKEN_CACHE_DIR": str(self.lab / "missing")}),
            patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"example"))),
        ):
            self.cli("usage", "--count-stdin", code=2)
        self.assertFalse((self.lab / "missing").exists())
