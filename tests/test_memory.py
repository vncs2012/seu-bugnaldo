"""Aprendizado revisado com arquivos e relatos sintéticos."""

import argparse
import contextlib
import io
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from bugnaldo import memory, orchestration, run_cli
from bugnaldo.team import compose
from bugnaldo.workspace import write_json


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(TemporaryDirectory()))
        self.repo = self.lab / "loja"
        self.repo.mkdir()
        self.home = self.lab / ".codex"
        self.home.mkdir()
        self.store = self.lab / "memoria.json"
        self.state = self.lab / "execucao.json"
        self.proposal = self.lab / "proposta.json"
        self.config = {
            "reuse": "independent",
            "rules": ["Confira o cálculo do frete."],
            "knowledge": [
                {"path": "frete.md", "roles": ["dev"]},
                {"path": "observacao.md", "roles": ["qa"]},
            ],
        }
        self.source = self.repo / "calculo.py"
        self.source.write_text("def calcular(): return 10\n")
        (self.repo / "frete.md").write_text("Frete tem regra de arredondamento.")
        (self.repo / "observacao.md").write_text("Roteiro funcional de QA.")
        self.team = compose(self.repo, self.config, [], [])

    def record(self, *, scope=None, task="Corrigir total do pedido", outcome="passed"):
        req = {
            "scope": ["calculo.py"] if scope is None else scope,
            "task": task,
            "accept": ["Conferir o resultado do frete"],
            "risk": "normal",
            "limit": 4000,
            "parallel": 1,
        }
        state = orchestration.start(self.repo, self.team, req)
        plan, layout = orchestration.restore(self.team, state)
        result = orchestration.reserve(
            self.repo,
            self.team,
            state,
            plan,
            layout,
            state["snapshot"],
            step="s1",
            agent=None,
            brief=True,
            codex=False,
            allow_edit=True,
        )
        orchestration.report(
            state,
            layout,
            state["snapshot"],
            ticket=result["ticket"],
            instance="instancia-origem",
            result={"outcome": outcome, "summary": "Resumo integral", "evidence": ["Evidência integral"]},
        )
        write_json(self.state, state)
        return layout["s1"]["role"]

    def propose(self, *, files=None, out=None, text="Frete arredonda somente ao final.", step="s1"):
        a = SimpleNamespace(
            operation="propose",
            state=self.state,
            step=step,
            file=files or [],
            text=text,
            out=out or self.proposal,
        )
        return memory.run(a, self.repo, self.home, self.team)

    def approve(self, *, proposal=None, store=None, team=None):
        a = SimpleNamespace(
            operation="approve", proposal=proposal or self.proposal, store=store or self.store
        )
        return memory.run(a, self.repo, self.home, team or self.team)

    def recall(self, query="frete", *, role="dev", team=None, repo=None, limit=1200):
        return memory.recall(repo or self.repo, team or self.team, role, query, self.store, limit=limit)

    def test_manual_preview_and_approval_keep_provenance_without_raw_report(self):
        self.record()
        result = self.propose()
        proposal = result["proposal"]
        self.assertFalse(self.store.exists())
        self.assertEqual({"calculo.py", "frete.md"}, proposal["anchors"].keys())
        self.assertEqual(proposal["role"], "dev")
        self.assertEqual(proposal["source"]["step"], "s1")
        self.assertEqual(len(proposal["source"]["revision"]), 64)
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            memory.human(result)
        for value in ("calculo.py", "frete.md", proposal["text"], proposal["source"]["revision"]):
            self.assertIn(value, stream.getvalue())
        self.assertTrue(self.approve()["added"])
        prior = self.store.read_bytes()
        self.assertFalse(self.approve()["added"])
        self.assertEqual(self.store.read_bytes(), prior)
        self.assertEqual(self.store.stat().st_mode & 0o777, 0o600)
        for value in ("Resumo integral", "Evidência integral", "instancia-origem", "Roteiro funcional de QA"):
            self.assertNotIn(value, prior.decode())
        self.assertEqual(self.recall()["items"][0]["source"], proposal["source"])

    def test_recall_reads_each_shared_reference_once_per_query(self):
        self.record()
        for index in range(3):
            proposal = self.lab / f"lição-{index}.json"
            self.propose(text=f"Regra de frete {index}", out=proposal)
            self.approve(proposal=proposal)
        with patch.object(memory, "_read", wraps=memory._read) as reader:
            self.assertEqual(len(self.recall(limit=4000)["items"]), 3)
            self.assertEqual([call.args[1] for call in reader.call_args_list].count("frete.md"), 1)
        self.source.write_text("def calcular(): return 20")
        self.assertEqual(self.recall()["stale"], 3)

    def test_irrelevant_other_role_and_checkout_are_isolated(self):
        self.record()
        self.propose()
        self.approve()
        self.assertFalse(self.recall("produto")["items"])
        self.assertFalse(self.recall(role="qa")["items"])
        other = self.lab / "outra-loja"
        other.mkdir()
        other_team = compose(other, {"reuse": "independent"}, [], [])
        self.assertFalse(self.recall(team=other_team, repo=other)["items"])
        changed = compose(self.repo, {**self.config, "rules": ["Confira novamente."]}, [], [])
        self.assertEqual(self.recall(team=changed)["items"], [])
        self.assertEqual(self.recall(team=changed)["stale"], 0)
        with self.assertRaises(ValueError):
            self.approve(team=changed)

    def test_changed_authorized_note_and_scoped_file_invalidate(self):
        self.record()
        self.propose()
        note = self.repo / "frete.md"
        old = note.read_text()
        note.write_text("Outra regra para o frete.")
        with self.assertRaises(ValueError):
            self.approve()
        self.assertFalse(self.store.exists())
        note.write_text(old)
        self.approve()
        unrelated = self.repo / "observacao.md"
        unrelated.write_text("Outro roteiro de QA sem relação com dev.")
        self.assertTrue(self.recall()["items"])
        note.write_text("Outra regra para o frete.")
        self.assertEqual(self.recall()["stale"], 1)
        note.write_text(old)
        self.assertTrue(self.recall()["items"])
        self.source.write_text("def calcular(): return 23\n")
        self.assertFalse(self.recall()["items"])
        self.assertEqual(self.recall()["stale"], 1)
        self.source.unlink()
        self.assertFalse(self.recall()["items"])

    def test_only_current_passed_report_and_explicit_reference_without_scope(self):
        role = self.record(scope=[], task="Analisar o frete")
        with self.assertRaises(ValueError):
            self.propose()
        self.assertEqual(self.propose(files=["calculo.py"])["proposal"]["role"], role)
        self.state.unlink()
        self.record(outcome="failed")
        with self.assertRaises(ValueError):
            self.propose(out=self.lab / "falhou.json")
        self.state.unlink()
        self.record()
        self.source.write_text("def calcular(): return 23\n")
        with self.assertRaises(ValueError):
            self.propose(out=self.lab / "mudou.json")

    def test_path_permissions_and_tampering(self):
        self.record()
        (self.repo / "atalho.py").symlink_to(self.source)
        os.link(self.source, self.lab / "link-real.py")
        with self.assertRaises(ValueError):
            self.propose()
        (self.lab / "link-real.py").unlink()
        (self.repo / "app.config.py").write_text("configuração sintética")
        for path in ("observacao.md", ".env", "app.config.py", "atalho.py", "../fora"):
            with self.assertRaises(ValueError):
                self.propose(files=[path])
        # Remova arquivos novos para obter um relato da revisão atual.
        self.state.unlink()
        self.record()
        with self.assertRaises(ValueError):
            self.propose(text="TOKEN=secreto-sintético")
        self.propose()
        self.store.write_text('{"arquivo":"preexistente"}')
        self.store.chmod(0o600)
        with self.assertRaises(ValueError):
            self.approve()
        self.assertIn("preexistente", self.store.read_text())
        self.store.unlink()
        self.store.symlink_to(self.proposal)
        with self.assertRaises(ValueError):
            self.approve()
        self.store.unlink()
        self.assertTrue(self.approve()["added"])
        self.store.chmod(0o644)
        with self.assertRaises(ValueError):
            self.recall()
        with self.assertRaises(ValueError):
            self.approve(store=self.repo / "memoria.json")
        with self.assertRaises(ValueError):
            self.approve(store=self.home / "memoria.json")
        original = json.loads(self.proposal.read_text())
        original["text"] = "Proposta alterada após a gravação."
        self.proposal.write_text(json.dumps(original))
        with self.assertRaises(ValueError):
            self.approve(store=self.lab / "nova-memoria.json")

    def test_concurrent_approvals_rank_by_relevance_and_recall_with_run_lock(self):
        self.record()
        self.propose(text="Confira frete, centavos e arredondamento.")
        another = self.lab / "outra-proposta.json"
        self.propose(out=another, text="Casos de frete.")
        with ThreadPoolExecutor(max_workers=3) as pool:
            requests = [
                pool.submit(self.approve, proposal=p) for p in (self.proposal, another, self.proposal)
            ]
            self.assertEqual(sum(ticket.result()["added"] for ticket in requests), 2)
        with run_cli._transaction(self.state), patch("fcntl.flock", side_effect=AssertionError):
            result = self.recall("frete e arredondamento")
        self.assertEqual(len(result["items"]), 2)
        self.assertIn("arredondamento", result["items"][0]["text"])
        self.assertEqual(self.recall("FRÉTE", limit=2)["items"], [])
        self.assertEqual(self.recall("FRÉTE", limit=2)["omitted"], 2)

    def test_parser_registers_explicit_memory_operations(self):
        root = argparse.ArgumentParser()
        actions = root.add_subparsers(required=True)

        def command(sub, name, desc):
            return sub.add_parser(name, help=desc)

        memory.add_parser(actions, command)
        args = root.parse_args(
            [
                "memory",
                "propose",
                "--team",
                "equipe.json",
                "--state",
                "estado.json",
                "--out",
                "proposta.json",
                "--step",
                "s1",
                "--text",
                "Aprendizado revisado",
                "--file",
                "calculo.py",
                "--file",
                "frete.md",
            ]
        )
        self.assertEqual(args.file, ["calculo.py", "frete.md"])
