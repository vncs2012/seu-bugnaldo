import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bugnaldo import codex_exec, independent

_BASE = "1" * 40


class IndependentTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="bugnaldo-independent-", dir="/tmp")
        self.addCleanup(temp.cleanup)
        self.tree = Path(temp.name)
        (self.tree / "novo.py").write_text("return 2\n", encoding="utf-8")
        (self.tree / "modo.sh").write_text("echo ok\nprintf ok", encoding="utf-8")
        current = SimpleNamespace(
            index={
                "tasks": [
                    {
                        "id": "a",
                        "task": "Calcule o saldo.",
                        "accept": ["Saldo correto.", "Relatório consistente."],
                        "depends_on": [],
                        "reads": ["notas-dos-autores.md"],
                    },
                    {
                        "id": "b",
                        "task": "Confira a relação entre os comandos.",
                        "accept": ["Comandos compatíveis."],
                        "depends_on": ["a"],
                    },
                ]
            },
            jobs={"a": {"summary": "RESUMO DO AUTOR", "history": "HISTÓRICO DO AUTOR"}},
        )
        assessment = SimpleNamespace(
            base=_BASE,
            revision="revisao-0123456789",
            report={"summary": "DIAGNÓSTICO LOCAL"},
            changes=[
                {
                    "task": "a",
                    "path": "novo.py",
                    "before_mode": None,
                    "after_mode": 0o644,
                    "before": None,
                    "after": b"CORPO DA MUDANCA",
                },
                {
                    "task": "a",
                    "path": "velho.py",
                    "before_mode": 0o644,
                    "after_mode": None,
                    "before": b"CORPO REMOVIDO",
                    "after": None,
                },
                {
                    "task": "a",
                    "path": "modo.sh",
                    "before_mode": 0o644,
                    "after_mode": 0o755,
                    "before": b"CORPO DO SCRIPT",
                    "after": b"CORPO DO SCRIPT",
                },
            ],
        )
        self.packet = independent.packet(current, assessment)
        self.approval = {
            "outcome": "passed",
            "summary": "Critérios confirmados.",
            "evidence": [
                "a [1-2] passed novo.py:1 — saldo coincide com relatório | "
                "b [1] passed modo.sh:2 — mesmos argumentos"
            ],
        }

    def test_packet_includes_exact_tasks_and_changes_without_author_content(self):
        briefing = codex_exec._briefing(self.tree, self.packet).decode()
        self.assertEqual(self.packet["code_access"], "read-only")
        self.assertEqual(self.packet["scope"], [])
        self.assertEqual(self.packet["revision"], "revisao-0123456789")
        self.assertEqual(self.packet["context"]["base"], _BASE)
        self.assertEqual(
            self.packet["context"]["tasks"],
            [
                {
                    "id": "a",
                    "task": "Calcule o saldo.",
                    "accept": ["Saldo correto.", "Relatório consistente."],
                    "depends_on": [],
                    "changes": [
                        {"path": "novo.py", "before_mode": None, "after_mode": "0644"},
                        {"path": "velho.py", "before_mode": "0644", "after_mode": None},
                        {"path": "modo.sh", "before_mode": "0644", "after_mode": "0755"},
                    ],
                },
                {
                    "id": "b",
                    "task": "Confira a relação entre os comandos.",
                    "accept": ["Comandos compatíveis."],
                    "depends_on": ["a"],
                    "changes": [],
                },
            ],
        )
        for omitted in ("RESUMO", "HISTÓRICO", "DIAGNÓSTICO", "CORPO", "notas-dos-autores.md"):
            self.assertNotIn(omitted, briefing)

    def test_oversized_briefing_is_rejected_without_truncating_packet(self):
        criteria = [str(number) + "x" * 499 for number in range(400)]
        self.packet["context"]["tasks"][0]["accept"] = criteria
        with self.assertRaisesRegex(ValueError, "excede o limite"):
            codex_exec._briefing(self.tree, self.packet)
        self.assertEqual(self.packet["context"]["tasks"][0]["accept"], criteria)

    def test_approval_requires_every_task_and_each_criterion(self):
        self.assertEqual(independent.validate(self.packet, self.approval), self.approval)
        for evidence in (
            [],
            ["a [1-2] passed novo.py:1 — saldo coincide com relatório"],
            ["a [1] passed novo.py:1 — saldo coincide com relatório | b [1] passed modo.sh:2 — ok"],
            ["a [1-3] passed novo.py:1 — saldo coincide com relatório | b [1] passed modo.sh:2 — ok"],
            ["a [1-2] failed novo.py:1 — saldo diverge | b [1] passed modo.sh:2 — ok"],
        ):
            with self.subTest(evidence=evidence), self.assertRaises(ValueError):
                independent.validate(self.packet, dict(self.approval, evidence=evidence))

    def test_failure_needs_concrete_location_and_routes_only_named_failures(self):
        result = {
            "outcome": "failed",
            "summary": "Uma falha nos critérios.",
            "evidence": [
                "b [1] passed modo.sh:2 — mesmos argumentos",
                "a [2] failed velho.py:arquivo — remoção do gerador de relatórios",
            ],
        }
        validated = independent.validate(self.packet, result)
        self.assertEqual(validated, result)
        independent.check_locations(self.tree, validated)
        self.assertEqual(independent.failed_tasks(self.packet, validated), ["a"])
        for reference in ("a [1] failed -", "x [1] failed novo.py:1", "a [1] failed ../../outside:5"):
            with self.subTest(reference=reference), self.assertRaises(ValueError):
                independent.validate(self.packet, dict(result, evidence=[f"{reference} — resultado"]))

    def test_location_checks_reject_missing_and_out_of_bounds_lines_and_links(self):
        real = self.tree / "modo.sh"
        (self.tree / "link.sh").symlink_to(real)
        (self.tree / "link-dir").symlink_to(self.tree, target_is_directory=True)
        for location in ("modo.sh:3", "novo.py:2", "missing:1", "link.sh:1", "link-dir/novo.py:1"):
            with self.subTest(location=location), self.assertRaisesRegex(ValueError, "caminho ou linha"):
                result = dict(
                    self.approval, outcome="failed", evidence=[f"a [1-2] failed {location} — falha ao ler"]
                )
                independent.check_locations(self.tree, independent.validate(self.packet, result))

    def test_blocked_has_no_failed_ids_and_can_explain_missing_evidence(self):
        result = {
            "outcome": "blocked",
            "summary": "Não pude verificar o relatório.",
            "evidence": ["a [2] blocked - — artefato ausente"],
        }
        self.assertEqual(independent.validate(self.packet, result), result)
        self.assertEqual(independent.failed_tasks(self.packet, result), [])

    def test_execute_uses_read_only_packet_and_preserves_usage(self):
        with patch.object(
            codex_exec, "execute", return_value=dict(self.approval, usage={"input_tokens": 7})
        ) as run:
            self.assertEqual(
                independent.execute(self.tree, self.packet, 90),
                dict(self.approval, usage={"input_tokens": 7}),
            )
            run.assert_called_once_with(self.tree, self.packet, timeout=90)
        with patch.object(codex_exec, "execute") as run:
            with self.assertRaisesRegex(ValueError, "somente de leitura"):
                independent.execute(self.tree, dict(self.packet, code_access="scoped-edit"), 90)
            run.assert_not_called()

    def test_execute_keeps_usage_when_reviewer_or_evidence_validation_fails(self):
        failed = codex_exec.CodexExecutionError("Prazo esgotado", {"input_tokens": 8})
        with patch.object(codex_exec, "execute", side_effect=failed):
            with self.assertRaises(codex_exec.CodexExecutionError) as raised:
                independent.execute(self.tree, self.packet, 90)
            self.assertIs(raised.exception, failed)

        for evidence in ([], ["a [1-2] passed novo.py:1 — ok | b [1] passed modo.sh:3 — ok"]):
            returned = dict(self.approval, evidence=evidence, usage={"input_tokens": 5})
            with self.subTest(evidence=evidence), patch.object(codex_exec, "execute", return_value=returned):
                with self.assertRaises(codex_exec.CodexExecutionError) as raised:
                    independent.execute(self.tree, self.packet, 90)
                self.assertEqual(raised.exception.usage, {"input_tokens": 5})

    def test_adapter_suppresses_project_docs_only_for_independent_review(self):
        def fake_run(command, tree, env, prompt, timeout):
            output = Path(command[command.index("--output-last-message") + 1])
            output.write_text(json.dumps(self.approval), encoding="utf-8")

        with (
            patch.object(codex_exec, "_run", side_effect=fake_run) as run,
            patch.object(codex_exec, "_environment", return_value=("/tmp/fake-codex", {})),
        ):
            for role in ("independent-review", "test"):
                with self.subTest(role=role):
                    codex_exec.execute(self.tree, dict(self.packet, role=role))
                    command = run.call_args.args[0]
                    self.assertEqual("project_doc_max_bytes=0" in command, role == "independent-review")
