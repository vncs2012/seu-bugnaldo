"""Entrevista, revisão, busca e delegação offline, em um checkout descartável."""

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bugnaldo import cli, knowledge, planning, team
from bugnaldo.workspace import read_json


class VocabularyTests(unittest.TestCase):
    phrase = "reservar mercadoria no depósito"
    other = "segurar produto para retirada"
    task = "Preciso reservar uma mercadoria do depósito"
    rule = "Verifique o saldo do armazém.\nRegistre a quantidade disponível."
    setup = ("--set", "business=Loja", "--set", "rules=preservar o limite",
             "--set", "knowledge=guia.md", "--set", "readers=dev")
    finish = ("--set", "mode=balanced", "--set", "required=nenhum", "--set", "reuse=independent")

    def setUp(self):
        self.lab = Path(self.enterContext(TemporaryDirectory()))
        self.repo = self.lab / "loja"
        self.repo.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.lab / "h"),
                                                 "CODEX_HOME": str(self.lab / "h/.codex")}))
        self.guide = self.repo / "guia.md"
        self.body = "Rotina de expedição.\n\n" + self.rule + "\n\n" + "Histórico da loja. " * 50
        self.guide.write_text(self.body)
        (self.repo / "loja.py").write_text("pass\n")
        self.team = self.lab / "equipe.json"
        self.draft = self.lab / "rascunho.json"
        self.confirm = ("--set", f"vocabulary=4:{self.phrase}|3:{self.other}")

    def call(self, *args, rc=0):
        with redirect_stdout(io.StringIO()) as stream:
            status = cli.main([*map(str, args), "--repo", str(self.repo), "--json"])
        result = json.loads(stream.getvalue())
        self.assertEqual(status, rc, result)
        self.assertNotIn(self.other, stream.getvalue())
        return result

    def init(self, *extra):
        return self.call("init", *self.setup, *self.confirm, *self.finish, "--out", self.team, *extra)

    def search(self, query=None, *, role="dev", file=None, rc=0):
        return self.call(
            "search", "--team", file or self.team, "--role", role, "--query", query or self.task, rc=rc
        )

    def test_guided_optional_only_and_saved_locally(self):
        proposal = self.init()
        self.assertNotIn("vocabulary", proposal["team"])
        saved = read_json(self.team)
        self.assertEqual(len(saved["vocabulary"]), 2)
        self.assertEqual(saved["vocabulary"][0]["line"], 3)
        self.assertNotIn(self.rule, str(saved))
        before = self.team.read_bytes()
        with patch.object(planning, "_read_note", wraps=planning._read_note) as read:
            answer = self.search()
            self.assertEqual(read.call_count, 1)
        self.assertEqual(answer["sources"], [{"path": "guia.md", "topic": "guia",
                                              "text": self.rule, "start_line": 3, "end_line": 4}])
        self.assertEqual(self.search("RESERVAR MERCADORIA no deposito")["sources"],
                         answer["sources"])
        self.assertEqual(self.team.read_bytes(), before)

    def test_old_interview_has_same_steps_and_no_implicit_approval(self):
        result = self.call("init", *self.setup, *self.finish, "--out", self.team)
        self.assertIsNone(result["next"])
        self.assertNotIn("vocabulary", read_json(self.team))
        self.assertFalse(self.search()["sources"])
        self.assertEqual(self.search("saldo")["sources"][0]["text"], self.rule)

    def test_draft_resume_repair_and_reader_change(self):
        args = ("init", "--draft", self.draft)
        partial = self.call(*args, *self.setup, *self.confirm, "--compact")
        self.assertEqual(partial["next"]["key"], "reuse")
        self.call(*args, "--resume", *self.finish, "--out", self.team)
        self.assertTrue(self.search()["sources"])
        self.call(*args, "--resume", "--set", "readers=dev,qa")
        self.assertNotIn("vocabulary", read_json(self.draft)["answers"])
        self.call(*args, "--resume", *self.confirm)
        self.call(*args, "--resume", "--set", "knowledge=nenhuma")
        self.assertNotIn("vocabulary", read_json(self.draft)["answers"])

    def test_changed_source_not_reconfirmed_by_resume(self):
        args = ("init", "--draft", self.draft)
        self.call(*args, *self.setup, *self.confirm)
        self.guide.write_text(self.body + "\nNova informação")
        self.call(*args, "--resume", *self.finish, "--out", self.team)
        self.assertTrue(self.search()["needs_confirmation"])
        self.call(*args, "--resume", "--set", "vocabulary=-")
        self.assertNotIn("vocabulary", read_json(self.draft)["answers"])

    def test_authorization_never_propagates_to_other_roles_or_projects(self):
        self.init()
        with patch.object(planning, "_read_note", side_effect=AssertionError):
            other = self.search(role="qa")
        self.assertFalse(other["sources"])
        self.assertNotIn("needs_confirmation", other)
        self.assertEqual(other["reads"], 0)
        self.repo = self.lab / "outro"
        self.repo.mkdir()
        self.assertIn("checkout", self.search(rc=2)["error"])

    def test_ambiguous_negated_or_uncertain_does_not_choose_even_with_lexical_hits(self):
        self.init()
        for text in ("Desconsidere " + self.phrase, self.phrase + " ou conferir o saldo",
                     "Não consigo " + self.phrase, self.phrase + " / localizar estoque",
                     "Ignore o pedido de " + self.phrase, "exemplo de " + self.phrase,
                     "Qual é o prazo da entrega?"):
            with self.subTest(text=text):
                r = self.search(text)
                self.assertEqual(r["sources"], [])
                self.assertTrue(r["needs_confirmation"])

    def test_two_confirmed_targets_are_not_tiebroken(self):
        self.call("init", *self.setup, "--set", f"vocabulary=1:{self.phrase}|3:{self.phrase}",
                  *self.finish, "--out", self.team)
        self.assertTrue(self.search()["needs_confirmation"])
        self.assertEqual(self.search()["sources"], [])

    def test_conflicting_literal_in_another_authorized_note_is_not_ignored(self):
        self.init()
        (self.repo / "outra.md").write_text("Outro fluxo para " + self.phrase)
        more = self.lab / "ampliada.json"
        self.call("team", "refine", "--team", self.team, "--role", "dev", "--note", "outra.md", "--out", more)
        found = self.search(file=more)
        self.assertTrue(found["needs_confirmation"])
        self.assertEqual(found["sources"], [])
        self.assertEqual(found["reads"], 2)

    def test_compact_proposal_and_draft_with_models_keep_the_terms_local(self):
        args = ("init", "--draft", self.draft)
        partial = self.call(*args, *self.setup, *self.confirm, *self.finish, "--models", "--compact")
        self.assertEqual(partial["next"]["key"], "models")
        self.assertNotIn(self.phrase, str(partial))
        self.assertEqual(read_json(self.draft)["type"], "interview-v2")
        resumed = self.call(*args, "--resume", "--compact")
        self.assertEqual(resumed["next"]["key"], "models")
        self.assertNotIn(self.phrase, str(resumed))

    def test_changed_or_missing_note_blocks_reuse_and_rejects_link(self):
        self.init()
        self.guide.write_text("saldo diferente\n\n" + self.rule)
        self.assertTrue(self.search()["needs_confirmation"])
        self.guide.unlink()
        self.assertTrue(self.search()["needs_confirmation"])
        (self.lab / "copia.md").write_text(self.body)
        self.guide.symlink_to(self.lab / "copia.md")
        self.assertTrue(self.search()["needs_confirmation"])

    def test_reject_bad_consent_roles_lines_and_counts(self):
        self.init()
        saved = read_json(self.team)
        for change in ({"confirmed": 1}, {"confirmed": False}, {"roles": ["qa"]}, {"line": False},
                       {"roles": []}, {"path": "outra.md"}, {"phrase": "TOKEN=nao-real"},
                       {"sha256": "0"}, {"unexpected": True}):
            bad = deepcopy(saved)
            bad["vocabulary"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                team.compose(self.repo, bad, [], [], defer_notes=True)
        with self.assertRaises(ValueError):
            team.compose(self.repo, dict(saved, vocabulary=saved["vocabulary"] * 33), [], [])

    def test_invalid_bindings_do_not_save_a_team_or_disclose_contents(self):
        for value in ("1:estoque", "2:reservar mercadoria", "99:reservar mercadoria",
                      "reservar mercadoria", "1:TOKEN=segredo", "6:reservar mercadoria"):
            with self.subTest(value=value):
                r = self.call("init", *self.setup, "--set", "vocabulary=" + value, *self.finish,
                              "--out", self.team, rc=2)
                self.assertNotIn("segredo", str(r))
                self.assertFalse(self.team.exists())
        self.call("init", *self.confirm, rc=2)
        self.guide.write_text("TOKEN=segredo")
        self.call("init", *self.setup, *self.confirm, rc=2)

    def test_refine_existing_team_approve_and_revoke_without_modifying_original(self):
        self.guide.write_text(self.rule)
        self.call("init", *self.setup, *self.finish, "--out", self.team)
        original = self.team.read_bytes()
        def change(source, dest, role, phrase, **opts):
            return self.call("team", "refine", "--team", source, "--role", role, "--note", "guia.md",
                             "--vocabulary", phrase, "--out", dest, **opts)
        revised = self.lab / "revisada.json"
        change(self.team, revised, "qa", self.phrase, rc=2)
        self.assertFalse(revised.exists())
        updated = change(self.team, revised, "dev", self.phrase)
        self.assertEqual(updated["changes"][0]["field"], "vocabulary")
        self.assertEqual(self.search(file=revised)["sources"][0]["text"], self.rule)
        removed = self.lab / "retirada.json"
        change(revised, removed, "dev", "-")
        self.assertFalse(self.search(file=removed)["sources"])
        self.assertNotIn("vocabulary", read_json(removed))
        self.assertEqual(original, self.team.read_bytes())

    def test_new_reader_does_not_inherit_confirmations_and_removal_cleans_bindings(self):
        self.init()
        more = self.lab / "outra.json"
        self.call("team", "refine", "--team", self.team, "--role", "qa", "--note", "guia.md", "--out", more)
        self.assertEqual(self.search(file=more, role="qa")["sources"], [])
        fewer = self.lab / "menos.json"
        self.call("team", "refine", "--team", more, "--role", "dev", "--remove",
                  "--drop-references", "--out", fewer)
        self.assertNotIn("vocabulary", read_json(fewer))

    def test_focus_auto_and_dispatch_without_model_or_vocabulary_payload(self):
        self.init()
        opts = ("--team", self.team)
        request = ("--task", self.task, "--accept", "Teste passa")
        for selection in ("--focus", "--auto-context"):
            with patch.object(planning, "_read_note", wraps=planning._read_note) as read:
                r = self.call("context", *opts, *request, "--role", "dev", selection)["block"]
                self.assertEqual(read.call_count, 1)
            self.assertEqual(r["sources"][0]["text"], self.rule)
            self.assertNotIn("sha256", str(r))
            self.assertNotIn("Histórico", str(r))
        state = self.lab / "estado.json"
        run = (*opts, "--state", state)
        self.call("run", "start", *run, *request, "--scope", "loja.py")
        packet = self.call("run", "dispatch", *run, "--brief", "--allow-edit", "--auto-context")["packet"]
        self.assertEqual(packet["context"]["sources"][0]["text"], self.rule)
        self.assertNotIn(self.other, state.read_text())
        self.assertNotIn("vocabulary", str(packet))

    def test_auto_preserves_normative_paragraphs_and_focus_stops_on_uncertainty(self):
        self.guide.write_text(self.body + "\n\nNunca exponha dados pessoais.")
        self.init()
        args = ("context", "--team", self.team, "--role", "dev", "--accept", "Teste passa")
        block = self.call(*args, "--task", self.task, "--auto-context")["block"]
        self.assertIn("Nunca exponha dados", str(block["sources"]))
        for mode in ("--focus", "--auto-context"):
            error = self.call(*args, "--task", "Não quero " + self.phrase, mode, rc=2)["error"]
            self.assertIn("Confirme", error)

    def test_limits_are_enforced_without_silent_partial_rule(self):
        self.init()
        r = knowledge.excerpts(self.repo, read_json(self.team), "dev", self.task, limit=130)
        self.assertTrue(r["incomplete"] and r["truncated"])
        self.assertEqual(r["sources"], [])
        self.assertLessEqual(planning._bytes(r), 130)

    def test_legacy_note_search_without_term_still_works(self):
        self.init()
        self.assertEqual(self.search("expedição")["sources"][0]["start_line"], 1)
        self.assertFalse(self.search(role="qa")["sources"])
