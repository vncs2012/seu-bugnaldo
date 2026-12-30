"""Testes diretos dos comandos compactos, sem passar pelo parser raiz."""

import contextlib
import io
import json
import os
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from bugnaldo import fast_flow
from bugnaldo.cli import main, _load

ROOT = Path(__file__).resolve().parents[1]


class FastFlowTests(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(TemporaryDirectory()))
        self.repo = shutil.copytree(ROOT / "examples/store", self.lab / "repo")
        (self.repo / "loja.py").write_text("antes")
        self.home = self.lab / "home"
        self.codex = self.home / ".codex"
        self.codex.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "CODEX_HOME": str(self.codex)}))
        self.team = self.lab / "team.json"
        self.state = self.lab / "run.json"
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = main(["init", "--out", str(self.team), "--repo", str(self.repo), "--json"])
        self.assertEqual(code, 0, output.getvalue())

    def args(self, command, **overrides):
        values = {
            "command": command,
            "team": self.team,
            "state": self.state,
            "task": "Corrigir total do pedido",
            "accept": ["Total com frete"],
            "risk": "auto",
            "scope": ["loja.py"],
            "parallel": 1,
            "limit": 4000,
            "lean": False,
            "policy": None,
            "history": None,
            "auto_budget": False,
            "token_budget": None,
            "reserve_tokens": None,
            "memory": None,
            "focus": None,
            "allow_edit": True,
            "agent": None,
            "brief": True,
            "step": None,
            "reserve": True,
            "model": None,
            "counts": None,
            "ticket": None,
            "instance": None,
            "outcome": None,
            "summary": None,
            "evidence": [],
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def invoke(self, args, prepare=None):
        return fast_flow.run(args, self.repo, self.codex, _load, prepare=prepare)

    def test_orchestrate_reserves_and_prepares_before_persisting(self):
        seen = {}

        def prepare(args, repo, state, reservation):
            seen["state_file_exists"] = self.state.exists()
            seen["repo"] = repo
            self.assertEqual(state["steps"][reservation["packet"]["id"]]["status"], "running")
            reservation["prepared"] = "files-ready"

        result = self.invoke(self.args("orchestrate"), prepare=prepare)
        self.assertEqual(result["next"]["action"], "wait")
        self.assertEqual(result["reservation"]["prepared"], "files-ready")
        self.assertFalse(seen["state_file_exists"])
        self.assertEqual(seen["repo"], self.repo)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        saved = json.loads(self.state.read_text())
        self.assertEqual(sum(row["status"] == "running" for row in saved["steps"].values()), 1)
        self.assertNotIn("_fast_flow_team", saved)

    def test_advance_keeps_valid_report_when_optional_reservation_is_blocked(self):
        initial = self.invoke(self.args("orchestrate"))
        report = self.args(
            "advance",
            task=None,
            accept=None,
            ticket=initial["reservation"]["ticket"],
            instance="client-one",
            outcome="passed",
            summary="Etapa concluída",
            evidence=["Evidência revisada"],
            brief=False,
            agent="nome-que-nao-existe",
        )

        result = self.invoke(report)
        self.assertEqual(result["recorded"], "s1")
        self.assertIsNone(result["reservation"])
        self.assertIn("nome exato", result["reservation_error"])
        self.assertEqual(result["next"]["action"], "dispatch")
        saved = json.loads(self.state.read_text())
        self.assertEqual(saved["steps"]["s1"]["status"], "passed")
        self.assertEqual(saved["steps"]["s1"]["result"]["summary"], "Etapa concluída")
        self.assertFalse(any(row["status"] == "running" for row in saved["steps"].values()))


if __name__ == "__main__":
    unittest.main()
