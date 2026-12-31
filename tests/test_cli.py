"""Acceptance tests of the CLI with temporary projects and client directories."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bugnaldo.cli import main

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class CliTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.home = self.root / "user"
        self.codex = self.home / ".codex"
        (self.codex / "agents").mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "CODEX_HOME": str(self.codex)}))
        self.repo = shutil.copytree(EXAMPLES / "store", self.root / "loja")
        self.team = self.root / "team.json"
        self.dest = self.root / "laboratorio"
        self.draft = self.root / "draft.json"
        self.start = ("init", "--draft", self.draft)
        self.options = ("--team", self.team, "--dest", self.dest)
        self.task = (
            "--team",
            self.team,
            "--task",
            "Corrigir permissão de pedidos",
            "--accept",
            "Isolar as lojas",
        )

    def cli(self, *args, error=False, repo=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = main([*map(str, args), "--repo", str(repo or self.repo), "--json"])
        data = json.loads(output.getvalue())
        self.assertEqual(code, 2 if error else 0, data)
        self.assertEqual(data["schema"], 1)
        return data

    def agent(self, name):
        path = self.codex / "agents" / f"{name}.toml"
        path.write_text(f'name="{name}"\ndescription="Serviços web"\ndeveloper_instructions="Teste."\n')
        return path

    def test_roundtrip_empty_installation(self):
        data = self.cli("init", "--out", self.team)["team"]
        self.assertEqual({r["origin"] for r in data["roles"]}, {"generated"})
        self.assertEqual(self.team.stat().st_mode & 0o777, 0o600)
        before = self.cli("team", "preview", *self.options)
        self.assertFalse(self.dest.exists())
        after = self.cli("team", "apply", *self.options)
        self.assertEqual(before["files"], after["files"])
        profiles = sorted((self.dest / "agents").glob("*.toml"))
        self.assertEqual(len(profiles), 4)
        self.assertIn("Python", tomllib.loads(profiles[0].read_text())["developer_instructions"])
        inventory = self.cli("discover", "--codex-home", self.dest)
        self.assertEqual(inventory["counts"], {"agent": 4, "skill": 1})
        self.assertTrue(all(x["available"] is None for x in inventory["resources"]))
        self.assertTrue(
            all(x["action"] == "unchanged" for x in self.cli("team", "apply", *self.options)["files"])
        )
        self.cli("team", "revert", "--dest", self.dest)
        self.assertFalse(any(x.is_file() for x in self.dest.rglob("*")))

    def test_compact_interview_previews_then_saves_confirmed_fields_together(self):
        start = self.cli("init", "--strategy", "guided", "--compact")
        self.assertTrue(start["preview"]["provisional"])
        self.assertEqual(len(start["preview"]["roles"]), 4)
        self.assertIn("observed", start)
        self.assertFalse(self.team.exists())
        result = self.cli(
            "init", "--strategy", "guided", "--compact", "--set", "business=Loja",
            "--set", "rules=Conferir estoque", "--set", "knowledge=docs/pedidos.md",
            "--set", "readers=dev,qa", "--set", "reuse=complete", "--set", "mode=balanced",
            "--set", "required=-", "--out", self.team,
        )
        self.assertTrue(result["saved_team"])
        self.assertIsNone(result["next"])
        self.assertTrue(self.team.is_file())
        self.assertFalse(self.draft.exists())

    def test_worker_brief_requires_explicit_compact_reservation(self):
        result = self.cli("orchestrate", *self.task, "--state", self.root / "state.json",
                          "--worker-brief", error=True)
        self.assertIn("--reserve", result["error"])

    def test_guided_pause_resume_known_backend_and_notes(self):
        existing = self.agent("backend")
        identity = existing.read_bytes()
        status = self.cli(*self.start, "--set", "business=Loja virtual", "--set", "rules=Isolar lojas")
        self.assertEqual(status["next"]["key"], "knowledge")
        self.assertTrue(status["saved_draft"])
        done = self.cli(
            *self.start,
            "--resume",
            "--set",
            "knowledge=docs/pedidos.md",
            "--set",
            "readers=qa,dev",
            "--set",
            "reuse=complete",
            "--set",
            "mode=balanced",
            "--set",
            "required=-",
            "--out",
            self.team,
        )
        self.assertIsNone(done["next"])
        self.assertEqual(done["team"]["business"], "Loja virtual")
        self.assertEqual(done["team"]["roles"][0]["origin"], "existing")
        self.cli("team", "apply", *self.options)
        self.assertEqual(len(list((self.dest / "agents").glob("*.toml"))), 3)
        self.assertEqual(existing.read_bytes(), identity)
        critical = self.cli("plan", *self.task, "--risk", "low")
        self.assertFalse(critical["executed"])
        self.assertEqual(set(critical["roles"]), {"dev", "tester", "qa", "reviewer"})
        self.assertEqual(critical["risk"], "high")
        for role in critical["roles"]:
            block = self.cli("context", *self.task, "--role", role)["block"]
            self.assertEqual(bool(block["sources"]), role in ("dev", "qa"))
        existing.unlink()
        self.assertEqual(self.cli("plan", *self.task)["agents"]["dev"]["origin"], "missing")

    def test_another_checkout_cannot_take_over(self):
        other = self.root / "outra"
        other.mkdir()
        self.cli("init", "--out", self.team)
        self.cli("team", "apply", *self.options)
        self.cli("plan", *self.task, repo=other, error=True)
        self.cli("team", "revert", "--dest", self.dest, repo=other, error=True)
        self.assertEqual(len(list((self.dest / "agents").glob("*.toml"))), 4)
        self.cli(*self.start, "--set", "business=Algo")
        self.cli(*self.start, "--resume", repo=other, error=True)

    def test_reserves_explicit_bindings_first(self):
        self.agent("dev-tester")
        self.agent("programador")
        cfg = self.root / "input.json"
        cfg.write_text(json.dumps({"bindings": {"tester": "dev-tester"}}))
        team = self.cli("init", "--config", cfg)["team"]
        self.assertEqual([r["agent"] for r in team["roles"][:2]], ["programador", "dev-tester"])
        cfg.write_text(json.dumps({"bindings": {"tester": "dev-tester", "dev": "dev-tester"}}))
        self.cli("init", "--config", cfg, error=True)

    def test_interview_only_saves_valid_answers(self):
        self.cli(*self.start, "--set", "business=Negócio", "--set", "rules=-")
        before = self.draft.read_bytes()
        self.cli(*self.start, "--resume", "--set", "knowledge=docs/ausente.md", error=True)
        self.assertEqual(before, self.draft.read_bytes())
        self.assertEqual(self.cli(*self.start, "--resume")["next"]["key"], "knowledge")
        self.cli(*self.start, "--resume", "--set", "knowledge=docs/pedidos.md")
        (self.repo / "docs/pedidos.md").unlink()
        self.assertEqual(self.cli(*self.start, "--resume")["next"]["key"], "knowledge")

    def test_interactive_terminal_and_duplicate_avoidance(self):
        args = ["init", "--repo", str(self.repo), "--draft", str(self.draft), "--out", str(self.team)]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with patch("builtins.input", side_effect=["Loja", "/pausa"]):
                self.assertEqual(main(args), 0)
            self.assertFalse(self.team.exists())
            with patch("builtins.input", side_effect=["-", "-", "independent", "economic", "-"]):
                self.assertEqual(main([*args, "--resume"]), 0)
        self.assertEqual(json.loads(self.team.read_bytes())["mode"], "economic")
        self.cli("init", "--out", self.team, error=True)

    def test_manual_and_import(self):
        self.cli("init", "--strategy", "manual", "--config", EXAMPLES / "team.json", "--out", self.team)
        self.assertIn("backend", self.cli("plan", *self.task)["roles"])
        imported = self.cli("init", "--strategy", "import", "--config", self.team)
        self.assertEqual(imported["team"]["knowledge"][0]["roles"], ["backend", "aceite"])
        self.agent("backend")
        existing = self.cli("init", "--strategy", "import")["team"]
        self.assertEqual(
            [r["origin"] for r in existing["roles"]], ["existing", "missing", "missing", "missing"]
        )

    def test_ignore_commands_and_reject_credential_and_unsafe_output(self):
        indicator = self.root / "trigger"
        (self.repo / "AGENTS.md").write_text(f"touch {indicator}\ntoken = dados-ficticios")
        (self.repo / "package.json").write_text(json.dumps({"scripts": {"test": f"touch {indicator}"}}))
        result = self.cli("inspect")
        self.assertNotIn("dados-ficticios", str(result))
        self.assertNotIn(str(indicator), str(result))
        self.assertFalse(indicator.exists())
        self.cli(*self.start, "--set", "rules=token=dados-ficticios", error=True)
        self.assertFalse(self.draft.exists())
        for path in (self.repo / "time.json", self.codex / "time.json"):
            self.cli("init", "--out", path, error=True)
            self.assertFalse(path.exists())

    @unittest.skipUnless(shutil.which("git"), "Git indisponível")
    def test_real_dirty_worktree_kept_intact(self):
        base = self.root / "base"
        branch = self.root / "copia"
        base.mkdir()

        def git(*args):
            return subprocess.run(
                ["git", "-c", "core.hooksPath=/dev/null", *args],
                cwd=base,
                env={
                    "HOME": str(self.home),
                    "PATH": os.defpath,
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_OPTIONAL_LOCKS": "0",
                },
                check=True,
                capture_output=True,
            ).stdout

        git("init", "-b", "main")
        (base / "README.md").write_text("Linha original")
        git("add", "README.md")
        git("-c", "user.name=Teste", "-c", "user.email=teste@example.invalid", "commit", "-m", "Base")
        git("worktree", "add", "--detach", str(branch))
        (branch / "README.md").write_text("Mudança do usuário")
        (branch / "novo.md").write_text("Pendente")
        before = git("-C", str(branch), "status", "--porcelain")
        self.assertEqual(self.cli("inspect", repo=branch)["git"]["kind"], "worktree")
        self.cli("discover", repo=branch)
        self.cli("init", repo=branch)
        self.assertEqual(git("-C", str(branch), "status", "--porcelain"), before)
        self.assertEqual((branch / "README.md").read_text(), "Mudança do usuário")
        self.assertEqual((branch / "novo.md").read_text(), "Pendente")

    def test_discovery_filter_precedes_pagination(self):
        (self.codex / "config.toml").write_text(
            '[mcp_servers.a]\nenabled=false\n[mcp_servers.b]\ncommand="never-launch"\n'
        )
        self.agent("backend")
        first = self.cli("discover", "--kind", "mcp", "--limit", 1)
        self.assertEqual(first["counts"], {"agent": 1, "mcp": 2})
        self.assertEqual(first["next_offset"], 1)
        self.assertFalse(first["resources"][0]["enabled"])
        other = self.cli("discover", "--kind", "mcp", "--limit", 1, "--offset", 1)
        self.assertEqual(other["resources"][0]["name"], "b")
        self.assertIsNone(other["next_offset"])
        self.assertNotIn("never-launch", str(other))

    def test_disabled_agent_and_synthetic_credential(self):
        self.agent("backend").write_text('name = "backend"\nenabled = false\n')
        time = self.cli("init")["team"]
        self.assertEqual(time["roles"][0]["origin"], "generated")
        data = self.cli(*self.start, "--set", "rules=EXAMPLE_API_TOKEN=exemplo-ficticio", error=True)
        self.assertNotIn("exemplo-ficticio", str(data))
        self.assertFalse(self.draft.exists())

    def test_selected_profiles_and_mandatory_role(self):
        self.agent("minha-api")
        result = self.cli(
            *self.start,
            "--set",
            "business=Loja",
            "--set",
            "rules=-",
            "--set",
            "knowledge=-",
            "--set",
            "reuse=choose",
            "--set",
            "bindings=dev=minha-api",
            "--set",
            "mode=economic",
            "--set",
            "required=qa",
            "--out",
            self.team,
        )
        self.assertEqual(result["team"]["roles"][0]["agent"], "minha-api")
        plan = self.cli("plan", "--task", "Corrigir README", "--accept", "Título", "--team", self.team)
        self.assertIn("qa", plan["roles"])
        self.assertIn("tester", plan["excluded"])

    def test_draft_cannot_overwrite_configuration(self):
        self.cli(*self.start, "--set", "business=A")
        initial = self.draft.read_bytes()
        self.cli(*self.start, "--resume", "--set", "business=B", "--out", self.draft, error=True)
        self.assertEqual(self.draft.read_bytes(), initial)
        custom = self.root / "origem"
        self.cli("init", "--codex-home", custom, "--out", custom / "perfil.json", error=True)
        self.assertFalse(custom.exists())

    def test_code_access_is_scoped_to_authorized_responsibilities(self):
        team = self.cli("init", "--out", self.team)["team"]
        access = {item["id"]: item["code_access"] for item in team["roles"]}
        self.assertEqual(
            access, {"dev": "scoped-edit", "qa": "read-only", "tester": "read-only", "reviewer": "read-only"}
        )
        plan = self.cli("plan", *self.task)
        self.assertEqual(plan["code_access"], access)
        self.cli("team", "apply", *self.options)
        profile = self.dest / "agents" / (team["roles"][-1]["agent"] + ".toml")
        self.assertIn("modo de leitura", tomllib.loads(profile.read_text())["developer_instructions"])
        team["roles"][-1]["code_access"] = "scoped-edit"
        self.team.write_text(json.dumps(team))
        self.cli("plan", *self.task, error=True)

    def test_analysis_restricts_even_the_developer_profile(self):
        cfg = self.root / "manual.json"
        cfg.write_text(
            json.dumps({"roles": [{"id": "dev", "mission": "Implementar.", "capabilities": ["develop"]}]})
        )
        self.cli("init", "--config", cfg, "--out", self.team)
        for request in (
            "Só quero entender os pedidos",
            "Corrigir permissões? Por enquanto sem mexer em nada",
        ):
            task = ("--team", self.team, "--task", request, "--accept", "Descrever a regra")
            plan = self.cli("plan", *task)
            self.assertEqual(plan["intent"], "analysis")
            self.assertEqual(plan["code_access"], {"dev": "read-only"})
            block = self.cli("context", *task, "--role", "dev")["block"]
            self.assertEqual(block["code_access"], "read-only")
