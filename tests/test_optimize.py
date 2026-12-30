"""O contexto adaptativo é local, limitado e preserva o contrato do papel."""

import contextlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bugnaldo import brief, memory, planning, revision, workspace


class OptimizeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "loja"
        self.root.mkdir()
        self.team = {
            "project": workspace.project_id(self.root),
            "knowledge": [],
            "business": "Controle de pedidos",
            "rules": ["Revise os resultados no escopo."],
            "roles": [
                {
                    "id": "dev",
                    "mission": "Alterar somente o fluxo autorizado.",
                    "instructions": ["Preserve a trilha de auditoria."],
                    "skills": ["testes"],
                    "tools": ["editor"],
                },
                {"id": "qa", "mission": "Conferir", "instructions": []},
            ],
        }
        self.plan = {
            "project": self.team["project"],
            "task": "Corrigir o recibo.",
            "acceptance": ['A conciliação mantém o valor "íntegro".'],
            "roles": ["dev", "qa"],
            "intent": "change",
            "code_access": {"dev": "scoped-edit", "qa": "read-only"},
            "steps": [{"role": "dev", "responsibility": "implementação"}],
        }

    def note(self, name, value, role="dev"):
        file = self.root / name
        file.write_text(value, encoding="utf-8")
        self.team["knowledge"].append({"path": name, "topic": name, "roles": [role]})
        return file

    def block(self, limit=4000, *, focus=True, **extra):
        return brief.context(self.team, self.plan, "dev", self.root, limit, focus=focus, **extra)

    def test_parser_limits_auto_to_the_context_commands_and_preserves_focus(self):
        from bugnaldo import cli

        parser = cli.parser()
        context = ["context", "--team", "team.json", "--task", "task", "--accept", "ok", "--role", "dev"]
        run = ["--team", "team.json", "--state", "state.json"]
        for argv in (context, ["run", "dispatch", *run, "--brief"], ["run", "codex", *run, "--allow-exec"]):
            with self.subTest(argv=argv):
                self.assertIsNone(parser.parse_args(argv).focus)
                self.assertEqual(parser.parse_args([*argv, "--focus"]).focus, "")
                self.assertEqual(parser.parse_args([*argv, "--focus", "recibo"]).focus, "recibo")
                self.assertIs(parser.parse_args([*argv, "--auto-context"]).focus, True)
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    parser.parse_args([*argv, "--auto-context", "--focus", "recibo"])

    def test_selects_matching_paragraphs_from_criteria_and_reads_each_permitted_note_once(self):
        self.note(
            "procedimento.md",
            "História antiga.\n\n"
            + "Exemplo histórico. " * 400
            + "\n\nA conciliação mantém o valor.\nConferência por lote.\n\nNunca descarte o registro original.",
        )
        self.note("regras.md", "Nunca altere comprovantes arquivados.")
        self.note("privada.md", "A conciliação menciona material reservado.", role="qa")
        # Duas autorizações idênticas não exigem uma segunda leitura.
        self.team["knowledge"].append(self.team["knowledge"][0])

        checklist = ["Validar gravação."]
        with patch.object(planning, "_read_note", wraps=planning._read_note) as reader:
            block = self.block(checklist=checklist)
        self.assertEqual(
            [call.args[1] for call in reader.call_args_list], [["procedimento.md"], ["regras.md"]]
        )
        self.assertEqual(block["selection"], "focused")
        self.assertEqual(block["optimization"]["reason"], "smaller")
        self.assertGreater(block["optimization"]["full_bytes"], 4000)
        self.assertLess(block["optimization"]["focused_bytes"], 4000)
        self.assertEqual(block["reads"], 2)
        self.assertEqual(block["sources_omitted"], 0)
        self.assertFalse(block["truncated"])
        self.assertLessEqual(planning._bytes(block), 4000)
        measured = {key: value for key, value in block.items() if key not in {"selection", "optimization"}}
        self.assertEqual(
            block["optimization"]["focused_bytes"],
            len(json.dumps(measured, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
        )
        self.assertEqual(block["sources"][0]["start_line"], 5)
        self.assertEqual(block["sources"][0]["end_line"], 6)
        self.assertIn("conciliação", block["sources"][0]["text"])
        self.assertEqual(block["sources"][1]["text"], "Nunca descarte o registro original.")
        self.assertEqual(block["sources"][2]["text"], "Nunca altere comprovantes arquivados.")
        self.assertNotIn("privada.md", str(block))
        self.assertEqual(block, self.block(checklist=checklist))
        for field, expected in {
            "objective": self.plan["task"],
            "acceptance": self.plan["acceptance"],
            "mission": self.team["roles"][0]["mission"],
            "instructions": self.team["roles"][0]["instructions"],
            "rules": self.team["rules"],
            "skills": self.team["roles"][0]["skills"],
            "tools": self.team["roles"][0]["tools"],
            "role": "dev",
            "code_access": "scoped-edit",
            "responsibilities": ["implementação"],
            "checklist": checklist,
        }.items():
            self.assertEqual(block[field], expected)

    def test_reservation_can_budget_only_the_context_sent_to_the_agent(self):
        self.note("manual.md", "História antiga. " * 500 + "\n\n" + "Recibo atualizado. " * 10)
        limit = self.block()["optimization"]["focused_bytes"]
        self.assertTrue(self.block(limit=limit)["truncated"])
        block = self.block(limit=limit, audit_in_budget=False)
        self.assertEqual(block.pop("selection"), "focused")
        self.assertEqual(block.pop("optimization")["focused_bytes"], limit)
        self.assertEqual(planning._bytes(block), limit)
        self.assertFalse(block["truncated"])

    def test_uses_full_source_when_there_is_no_match_or_byte_saving(self):
        file = self.note("historico.md", "Balanço anual.")
        block = self.block()
        self.assertEqual(block["selection"], "full")
        self.assertEqual(block["optimization"]["reason"], "no_match")
        self.assertIsNone(block["optimization"]["focused_bytes"])
        self.assertEqual(block["sources"][0]["text"], "Balanço anual.")
        legacy = self.block(focus=None)
        self.assertNotIn("selection", legacy)
        self.assertEqual(
            block["optimization"]["full_bytes"],
            len(json.dumps(legacy, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
        )

        file.write_text("Recibo anual.", encoding="utf-8")
        block = self.block()
        self.assertEqual(block["selection"], "full")
        self.assertEqual(block["optimization"]["reason"], "no_savings")
        self.assertEqual(block["optimization"]["full_bytes"], block["optimization"]["focused_bytes"])
        self.assertEqual(self.block(focus="recibo")["selection"], "focused")

    def test_uses_bounded_fallback_when_focus_does_not_fit_or_sources_are_incomplete(self):
        self.note("relato.md", ("Histórico. " * 500) + "\n\nRecibo " + ('🙂 "\\ ' * 400))
        block = self.block(limit=1300)
        self.assertEqual(block["selection"], "full")
        self.assertEqual(block["optimization"]["reason"], "focused_over_limit")
        self.assertTrue(block["truncated"])
        self.assertLessEqual(planning._bytes(block), 1300)
        self.assertEqual(block["acceptance"], self.plan["acceptance"])

        self.note("segredos.md", "Recibo que não deve aparecer.")
        block = self.block(limit=1300)
        self.assertEqual(block["optimization"]["reason"], "incomplete_sources")
        self.assertEqual(block["sources_omitted"], 1)
        self.assertTrue(block["truncated"])
        self.assertEqual(block["reads"], 1)
        self.assertNotIn("segredos.md", str(block))
        with self.assertRaisesRegex(ValueError, "missão, o objetivo"):
            self.block(limit=300)

    def test_approved_memory_reuses_a_note_read_and_checks_for_staleness_on_every_call(self):
        note = self.note("manual.md", "Relato. " * 500 + "\n\nConciliação diária.")
        store = self.root.parent / "memoria.json"
        entry = {
            "type": "bugnaldo-memory-proposal-v1",
            "project": self.team["project"],
            "team": revision.digest(self.team),
            "role": "dev",
            "text": "Na conciliação confira o lote.",
            "files": [note.name],
            "anchors": memory._anchors(self.root, self.team, "dev", [note.name]),
            "source": {"step": "s1", "revision": "a" * 64, "report": "b" * 64},
        }
        entry["id"] = revision.digest(entry)
        store.write_text(json.dumps({"type": "bugnaldo-memory-store-v1", "entries": [entry]}))
        store.chmod(0o600)
        with (
            patch.object(memory, "_read", wraps=memory._read) as read_anchor,
            patch.object(planning, "_read_note", wraps=planning._read_note) as read_note,
        ):
            block = self.block(store=store)
        self.assertEqual([call.args[1] for call in read_anchor.call_args_list], [store.name, note.name])
        read_note.assert_not_called()
        self.assertEqual(block["selection"], "focused")
        self.assertEqual(block["memory"][0]["text"], entry["text"])
        self.assertEqual(block["reads"], 1)

        note.write_text("Uma nova conciliação.")
        changed = self.block(store=store)
        self.assertEqual(changed["memory"], [])
        self.assertEqual(changed["memory_stale"], 1)
