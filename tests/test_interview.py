"""Entrevista offline com metadados sintéticos e estado local."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bugnaldo.interview import guided
from bugnaldo.team import compose


class InterviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = self.root / "loja"
        self.repo.mkdir()
        for name in ("pedidos.md", "pagamentos.md", "senhas.md"):
            (self.repo / name).write_text("Corpo de exemplo reservado.", encoding="utf-8")
        self.draft = self.root / "rascunho.json"
        self.info = {
            "stack": ["Python"],
            "docs": ["pedidos.md", "pagamentos.md", "senhas.md"],
            "tests": ["python -m unittest discover"],
        }
        self.resources = [
            {"kind": "agent", "name": "meu-backend", "source": "personal", "description": "Serviços web"},
            {
                "kind": "agent",
                "name": "conferente",
                "source": "project",
                "description": "Testes automatizados",
            },
            {"kind": "agent", "name": "qa-antigo", "source": "project", "enabled": False},
        ]

    def interview(self, *updates, resume=False, interactive=False):
        return guided(
            self.repo,
            self.info,
            self.resources,
            draft=self.draft,
            resume=resume,
            updates=list(updates),
            interactive=interactive,
        )

    def test_diagnosis_keeps_observations_and_inferences_separate(self):
        start, _ = self.interview()
        self.assertEqual(start["next"]["key"], "business")
        self.assertIn("Python", start["next"]["context"])
        self.assertNotIn("senha", repr(start))
        self.assertNotIn("qa-antigo", start["observed"]["agents"])
        self.assertEqual(start["confirmed"], [])
        self.assertTrue(start["preview"]["provisional"])
        roles = {r["id"]: r for r in start["preview"]["roles"]}
        self.assertEqual(roles["dev"]["binding"], "inferred")
        self.assertEqual(roles["dev"]["source"], "personal")
        self.assertIn("nome", roles["dev"]["reason"])
        self.assertIsNone(roles["dev"]["available"])
        self.assertIn("descrição", roles["tester"]["reason"])
        self.assertNotIn("Corpo de exemplo", repr(start))
        self.assertNotIn("Serviços web", repr(start))

    def test_options_and_preview_follow_confirmed_answers(self):
        status, config = self.interview(
            "business=Atendentes da loja conferem um pedido.",
            "rules=Permissões isolam as lojas.|O estorno deve ser confirmado.",
            "knowledge=nenhuma",
        )
        self.assertIsNone(config)
        self.assertEqual(status["next"]["recommendation"]["value"], "complete")
        self.assertEqual(len(status["next"]["options"]), 4)
        self.assertEqual(
            set(status["inferred"]["risk_signals"]), {"permissões ou acesso", "pagamentos ou dinheiro"}
        )
        mode, _ = self.interview("reuse=Só existentes", resume=True)
        self.assertEqual(mode["next"]["recommendation"]["value"], "rigorous")
        self.assertTrue(any("qa" in gap for gap in mode["gaps"]))
        done, config = self.interview("mode=Equilibrado.", "required=desenvolvimento e QA", resume=True)
        self.assertIsNone(done["next"])
        self.assertFalse(done["preview"]["provisional"])
        self.assertEqual(config["reuse"], "only")
        self.assertEqual(config["mode"], "balanced")
        self.assertEqual(config["required"], ["dev", "qa"])
        self.assertEqual(config["business"], "Atendentes da loja conferem um pedido.")
        self.assertEqual(config["rules"][0], "Permissões isolam as lojas.")
        actual = compose(self.repo, config, self.resources, self.info["stack"])
        self.assertEqual(
            [(r["id"], r["agent"], r["origin"]) for r in done["preview"]["roles"]],
            [(r["id"], r["agent"], r["origin"]) for r in actual["roles"]],
        )
        self.assertEqual(json.loads(self.draft.read_text())["answers"]["required"], "dev,qa")

    def test_note_candidates_use_names_and_require_explicit_confirmation(self):
        status, _ = self.interview("business=Loja", "rules=Pedidos de uma loja ficam isolados.")
        self.assertEqual(status["next"]["key"], "knowledge")
        self.assertEqual(status["inferred"]["note_candidates"], ["pedidos.md"])
        self.assertNotIn("knowledge", status["confirmed"])
        self.assertIn("pedidos.md", status["next"]["context"])
        self.assertIn("pagamentos.md", status["observed"]["docs"])

    def test_knowledge_correction_and_missing_file_reopen_readers(self):
        reuse, _ = self.interview(
            "business=Loja", "rules=nenhuma", "knowledge=pedidos.md", "readers=desenvolvimento e QA"
        )
        self.assertEqual(reuse["next"]["key"], "reuse")
        changed, _ = self.interview("knowledge=pagamentos.md", resume=True)
        self.assertEqual(changed["next"]["key"], "readers")
        self.assertNotIn("readers", changed["confirmed"])
        self.interview("readers=QA", resume=True)
        (self.repo / "pagamentos.md").unlink()
        resumed, _ = self.interview(resume=True)
        self.assertEqual(resumed["next"]["key"], "knowledge")
        self.assertNotIn("readers", json.loads(self.draft.read_text())["answers"])

    def test_explicit_bindings_stay_distinct_and_policy_changes_clear_them(self):
        pending, _ = self.interview("business=Loja", "rules=nenhuma", "knowledge=nenhum", "reuse=vincular")
        self.assertIn("dev=meu-backend", pending["next"]["context"])
        mode, _ = self.interview("bindings=desenvolvimento=MeuPerfil", resume=True)
        role = mode["preview"]["roles"][0]
        self.assertEqual(
            (role["binding"], role["origin"], role["agent"]), ("confirmed", "missing", "MeuPerfil")
        )
        independent, _ = self.interview("reuse=independente", resume=True)
        self.assertNotIn("bindings", independent["confirmed"])
        self.assertTrue(all(r["origin"] == "generated" for r in independent["preview"]["roles"]))

    def test_sensitive_input_is_redirected_and_batch_is_not_partially_saved(self):
        self.interview("business=Loja")
        before = self.draft.read_bytes()
        for invalid in ("rules=token=dados-ficticios", "knowledge=senhas.md"):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "canal autorizado") as error:
                    self.interview("business=Outro", invalid, resume=True)
                self.assertNotIn("dados-ficticios", str(error.exception))
                self.assertEqual(before, self.draft.read_bytes())

    def test_terminal_accepts_correction_and_resumes_with_portuguese_answers(self):
        output = io.StringIO()
        with (
            redirect_stdout(output),
            patch(
                "builtins.input",
                side_effect=[
                    "Loja",
                    "/corrigir business=Loja de exemplo",
                    "nenhuma",
                    "nenhuma",
                    "/pausa",
                ],
            ),
        ):
            pending, _ = self.interview(interactive=True)
        self.assertEqual(pending["next"]["key"], "reuse")
        self.assertIn("Prévia da equipe", output.getvalue())
        with (
            redirect_stdout(output),
            patch("builtins.input", side_effect=["completar", "equilibrado", "nenhum"]),
        ):
            _, config = self.interview(resume=True, interactive=True)
        self.assertEqual(config["business"], "Loja de exemplo")
        self.assertEqual(config["reuse"], "complete")
        self.assertEqual(config["required"], [])
