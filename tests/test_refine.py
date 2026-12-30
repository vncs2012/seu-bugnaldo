"""Revisões de equipe em projetos e catálogos sintéticos."""

import argparse
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from bugnaldo import refine
from bugnaldo.cli import main
from bugnaldo.discovery import discover_agents
from bugnaldo.team import compose
from bugnaldo.workspace import read_json, write_json


class RefineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.repo = self.root / "loja"
        self.repo.mkdir()
        self.home = self.root / "catalogo"
        (self.home / "agents").mkdir(parents=True)
        self.note = self.repo / "pedidos.md"
        self.note.write_text("CONTEÚDO EXCLUSIVO DA NOTA", encoding="utf-8")
        self.profile = self.home / "agents/backend.toml"
        self.profile.write_text(
            'name="backend"\ndescription="Serviços web"\ndeveloper_instructions="CORPO EXCLUSIVO DO PERFIL"\n',
            encoding="utf-8",
        )
        self.config = self.root / "team.json"
        resources = discover_agents(self.repo, self.home)
        saved = compose(self.repo, {}, resources, ["Python"])
        write_json(self.config, saved)
        self.team = compose(self.repo, saved, resources, ["Python"])
        root = argparse.ArgumentParser()
        self.parser = refine.add_parser(root.add_subparsers(required=True))

    def revise(self, *args, team=None, repo=None):
        a = self.parser.parse_args(["--team", str(self.config), *map(str, args)])
        return refine.run(a, repo or self.repo, self.home, team or self.team)

    def test_preview_reviser_role_and_roundtrip_to_new_file(self):
        previous = self.config.read_bytes()
        output = self.root / "saida" / "team.json"
        options = (
            "--role",
            "qa",
            "--mission",
            "Validar compras",
            "--specialty",
            "backend",
            "--instruction",
            "Exercite pedidos cancelados",
            "--note",
            self.note.name,
            "--note-topic",
            "Cancelamento",
            "--out",
            output,
        )
        preview = self.revise(*options, "--dry-run")
        self.assertFalse(preview["saved_team"])
        self.assertFalse(output.parent.exists())
        review = self.revise(*options)
        self.assertTrue(review["saved_team"])
        self.assertFalse(review["installed"])
        self.assertEqual(review["changes"], preview["changes"])
        actual = read_json(output)
        self.assertEqual(actual, review["team"])
        self.assertEqual(
            actual, compose(self.repo, actual, discover_agents(self.repo, self.home), ["Python"])
        )
        qa = next(role for role in actual["roles"] if role["id"] == "qa")
        self.assertEqual(qa["mission"], "Validar compras")
        self.assertEqual(qa["code_access"], "scoped-edit")
        self.assertIn("backend", qa["capabilities"])
        self.assertIn("Exercite pedidos cancelados", qa["instructions"])
        self.assertEqual(
            actual["knowledge"], [{"path": "pedidos.md", "roles": ["qa"], "topic": "Cancelamento"}]
        )
        self.assertEqual(self.config.read_bytes(), previous)
        visible = io.StringIO()
        with redirect_stdout(visible):
            refine.human(review)
        self.assertIn("Acesso ao código · só leitura → edição no escopo", visible.getvalue())
        self.assertNotIn("Exercite pedidos cancelados", visible.getvalue())
        self.assertNotIn("CONTEÚDO EXCLUSIVO", str(review))

    def test_bind_only_eligible_distinct_agents(self):
        second = self.home / "agents" / "observador.toml"
        second.write_text('name="observador"\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "elegível"):
            self.revise("--role", "qa", "--bind", "desconhecido")
        with self.assertRaisesRegex(ValueError, "distintos"):
            self.revise("--role", "qa", "--bind", "backend")
        review = self.revise("--role", "qa", "--bind", "observador")
        self.assertEqual(review["team"]["roles"][2]["agent"], "observador")
        self.assertEqual(
            review["changes"], [{"field": "binding", "before": "perfil proposto", "after": "vínculo local"}]
        )

    def test_generated_alternative_uses_proposal_and_keeps_source(self):
        original = self.profile.read_bytes()
        revised = self.revise("--role", "dev", "--alternative", "--mission", "Trabalhar apenas em pedidos")
        dev = revised["team"]["roles"][0]
        self.assertEqual(dev["origin"], "generated")
        self.assertNotEqual(dev["agent"], "backend")
        self.assertEqual(dev["mission"], "Trabalhar apenas em pedidos")
        self.assertNotIn("CORPO EXCLUSIVO", str(revised))
        self.assertEqual(self.profile.read_bytes(), original)
        self.assertEqual(list(self.profile.parent.iterdir()), [self.profile])

    def test_import_only_requires_explicit_reuse_change(self):
        team = compose(self.repo, {"reuse": "only"}, discover_agents(self.repo, self.home), [])
        with self.assertRaisesRegex(ValueError, "--reuse complete"):
            self.revise("--role", "dev", "--alternative", team=team)
        result = self.revise("--role", "dev", "--alternative", "--reuse", "complete", team=team)
        self.assertEqual(result["team"]["reuse"], "complete")
        self.assertEqual(result["team"]["roles"][1]["origin"], "missing")
        self.assertTrue(any(change["field"] == "reuse" for change in result["changes"]))

    def test_remove_requires_confirmation_for_notes_and_required_roles(self):
        team = compose(
            self.repo,
            {
                **self.team,
                "required": ["qa"],
                "knowledge": [
                    {"path": self.note.name, "roles": ["dev", "qa"], "topic": "Pedidos"},
                    {"path": self.note.name, "roles": ["qa"], "topic": "Aceite"},
                ],
            },
            discover_agents(self.repo, self.home),
            self.team["stack"],
        )
        with self.assertRaisesRegex(ValueError, "--drop-references"):
            self.revise("--role", "qa", "--remove", team=team)
        result = self.revise("--role", "qa", "--remove", "--drop-references", team=team)
        self.assertNotIn("qa", [role["id"] for role in result["team"]["roles"]])
        self.assertEqual(result["team"]["required"], [])
        self.assertEqual(
            result["team"]["knowledge"], [{"path": "pedidos.md", "roles": ["dev"], "topic": "Pedidos"}]
        )
        self.assertEqual(len(team["knowledge"]), 2)
        self.assertEqual({change["field"] for change in result["changes"]}, {"role", "knowledge", "required"})
        only_role = compose(self.repo, {**self.team, "roles": self.team["roles"][:1]}, [], [])
        with self.assertRaisesRegex(ValueError, "1 a 64"):
            self.revise("--role", "dev", "--remove", team=only_role)

    def test_add_and_require_new_role(self):
        options = (
            "--role",
            "dados",
            "--mission",
            "Validar a integridade dos pedidos",
            "--specialty",
            "dados",
        )
        with self.assertRaisesRegex(ValueError, "--add"):
            self.revise(*options)
        with self.assertRaisesRegex(ValueError, "já existe"):
            self.revise("--role", "qa", "--add")
        with self.assertRaisesRegex(ValueError, "--mission e --specialty"):
            self.revise("--role", "dados", "--add", "--mission", "Validar pedidos")
        revised = self.revise(*options, "--add", "--require", "--note", "pedidos.md")["team"]
        self.assertEqual(self.team["roles"], revised["roles"][:-1])
        self.assertEqual(revised["required"], ["dados"])
        self.assertEqual(revised["roles"][-1]["origin"], "generated")
        self.assertEqual(revised["knowledge"][0]["roles"], ["dados"])
        self.assertEqual(self.revise("--role", "qa", "--require")["team"]["required"], ["qa"])

    def test_cli_dispatches_preview_and_saves_a_team_for_plan(self):
        output = self.root / "revisada.json"
        common = ("--repo", str(self.repo), "--codex-home", str(self.home))
        refine_args = (
            "team",
            "refine",
            *common,
            "--team",
            str(self.config),
            "--role",
            "dados",
            "--add",
            "--mission",
            "Validar dados",
            "--specialty",
            "dados",
            "--require",
            "--out",
            str(output),
        )
        visible = io.StringIO()
        with redirect_stdout(visible):
            self.assertEqual(main([*refine_args, "--dry-run"]), 0)
        self.assertIn("Papel · ausente → incluído", visible.getvalue())
        self.assertFalse(output.exists())
        result = io.StringIO()
        with redirect_stdout(result):
            self.assertEqual(main([*refine_args, "--json"]), 0)
        payload = json.loads(result.getvalue())
        self.assertEqual(payload["command"], "team")
        self.assertTrue(payload["saved_team"])
        result = io.StringIO()
        with redirect_stdout(result):
            self.assertEqual(
                main(
                    [
                        "plan",
                        *common,
                        "--team",
                        str(output),
                        "--task",
                        "Atualizar pedidos",
                        "--accept",
                        "Verificar integridade",
                        "--json",
                    ]
                ),
                0,
            )
        self.assertIn("dados", json.loads(result.getvalue())["roles"])

    def test_rejects_foreign_project_and_linked_notes(self):
        other = self.root / "outro"
        other.mkdir()
        with self.assertRaisesRegex(ValueError, "outro checkout"):
            self.revise("--role", "qa", "--mission", "Revisar", repo=other)
        link = self.repo / "atalho.md"
        link.symlink_to(self.note)
        with self.assertRaisesRegex(ValueError, "link"):
            self.revise("--role", "qa", "--note", link.name)

    def test_rejects_protected_outputs_even_in_dry_run(self):
        lab = self.root / "laboratorio"
        lab.mkdir()
        (lab / ".seu-bugnaldo-publico.json").touch()
        bad = self.root / "atalho"
        bad.symlink_to(self.root, target_is_directory=True)
        for out in (
            self.config,
            self.repo / "team.json",
            self.home / "team.json",
            lab / "team.json",
            bad / "team.json",
            self.config / "team.json",
        ):
            with self.subTest(out=out), self.assertRaises(ValueError):
                self.revise("--role", "qa", "--mission", "Revisar", "--out", out, "--dry-run")

    def test_rejects_incomplete_or_mixed_edits(self):
        for options in (
            (),
            ("--drop-references", "--mission", "Revisar"),
            ("--remove", "--mission", "Revisar"),
            ("--note-topic", "Pedidos", "--mission", "Revisar"),
            ("--reuse", "complete", "--mission", "Revisar"),
            ("--alternative",),
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.revise("--role", "qa", *options)
