"""Comandos do terminal com checkout, catálogo e rascunho sintéticos."""

import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bugnaldo.cli import main


class InterviewTerminalTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.repo = root / "loja"
        self.repo.mkdir()
        self.catalog = root / "catalogo"
        self.catalog.mkdir()
        self.draft = root / "rascunho.json"
        self.out = root / "equipe.json"

    def cli(self, *options, answers=()):
        output = io.StringIO()
        with redirect_stdout(output), patch("builtins.input", side_effect=answers) as stdin:
            code = main(
                [
                    "init",
                    "--repo",
                    str(self.repo),
                    "--codex-home",
                    str(self.catalog),
                    "--draft",
                    str(self.draft),
                    "--out",
                    str(self.out),
                    *options,
                ]
            )
        self.assertEqual(code, 0, output.getvalue())
        return output.getvalue(), stdin.call_count

    def saved(self):
        return json.loads(self.draft.read_text())["answers"]

    def test_help_and_summary_keep_the_current_question_and_hide_answer_text(self):
        objective = "Objetivo interno fictício"
        rule = "Regra interna fictícia"
        output, prompts = self.cli(
            answers=("/ajuda", "/sugestao", objective, rule, "/resumo", "/pausa"),
        )

        self.assertEqual(prompts, 6)
        self.assertIn("/corrigir chave=valor", output)
        self.assertIn("Esta pergunta não tem recomendação.", output)
        self.assertIn(
            "Etapas respondidas · Objetivo do projeto (business), Regras de negócio (rules)", output
        )
        self.assertIn("Etapa atual · Nota de referência (knowledge)", output)
        self.assertIn("Rascunho salvo.", output)
        self.assertNotIn(objective, output)
        self.assertNotIn(rule, output)
        self.assertEqual(self.saved(), {"business": objective, "rules": rule})
        self.assertFalse(self.out.exists())

    def test_recommendations_and_corrections_persist_across_pause_and_resume(self):
        output, _ = self.cli(
            answers=("Loja", "Validar estornos", "nenhuma", "/sugestao", "/pausa"),
        )
        self.assertIn("Sugestão · Independente.", output)
        self.assertEqual(self.saved()["reuse"], "independent")
        self.assertNotIn("mode", self.saved())

        output, _ = self.cli(
            "--resume",
            answers=("/corrigir rules=nenhuma", "/sugestao", "nenhum"),
        )

        self.assertIn("Sugestão · Equilibrado.", output)
        team = json.loads(self.out.read_text())
        self.assertEqual((team["rules"], team["mode"], team["reuse"]), ([], "balanced", "independent"))

    def test_policy_confirmation_requires_an_explicit_answer(self):
        output, _ = self.cli(
            "--models",
            answers=(
                "Loja",
                "nenhuma",
                "nenhuma",
                "/sugestao",
                "/sugestao",
                "nenhum",
                "leve:1:500,forte:3:1500",
                "/sugestao",
                "sem limite",
                "/sugestao",
                "/resumo",
                "/pausa",
            ),
        )

        self.assertIn("Responda sim ou não para decidir sobre a política de modelos.", output)
        self.assertIn("Etapa atual · Confirmação da política de modelos (confirm_models)", output)
        self.assertEqual(self.saved()["preference"], "balanced")
        self.assertNotIn("confirm_models", self.saved())
        self.assertFalse(self.out.exists())

        self.cli("--resume", answers=("sim",))
        team = json.loads(self.out.read_text())
        self.assertEqual(team["model_policy"]["preference"], "balanced")

    def test_json_resume_stays_noninteractive_and_preserves_the_pending_recommendation(self):
        self.cli(
            answers=("Loja", "nenhuma", "nenhuma", "/pausa"),
        )
        before = self.draft.read_bytes()
        output, prompts = self.cli("--resume", "--json")

        self.assertEqual(prompts, 0)
        status = json.loads(output)
        self.assertEqual(status["schema"], 1)
        self.assertEqual(status["confirmed"], ["business", "rules", "knowledge"])
        self.assertEqual(status["next"]["key"], "reuse")
        self.assertEqual(status["next"]["recommendation"]["value"], "independent")
        self.assertEqual(self.draft.read_bytes(), before)
