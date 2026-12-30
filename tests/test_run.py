"""Fluxos completos com checkout sintético e instâncias de teste."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bugnaldo.cli import main

ROOT = Path(__file__).resolve().parents[1]


class RunTests(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(TemporaryDirectory()))
        self.repo = shutil.copytree(ROOT / "examples/store", self.lab / "repo")
        self.home = self.lab / "home"
        self.codex = self.home / ".codex"
        self.codex.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "CODEX_HOME": str(self.codex)}))
        self.team = self.lab / "team.json"
        self.state = self.lab / "run.json"
        self.code = self.repo / "loja.py"
        self.code.write_text("antes")
        self.call("init", "--out", self.team)
        self.options = ("--team", self.team, "--state", self.state)

    def call(self, *args, expected=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = main([*map(str, args), "--repo", str(self.repo), "--json"])
        data = json.loads(stream.getvalue())
        self.assertEqual(code, expected, data)
        return data

    def cmd(self, op, *args, expected=0):
        return self.call("run", op, *self.options, *args, expected=expected)

    def start(self, *args, task="Corrigir total do pedido", expected=0):
        return self.cmd(
            "start",
            "--task",
            task,
            "--accept",
            "Total com frete",
            "--scope",
            "loja.py",
            *args,
            expected=expected,
        )

    def reserve(self, *args, expected=0):
        return self.cmd("dispatch", "--brief", *args, expected=expected)

    def report(self, claim, instance, *extra, expected=0, outcome="passed", evidence=True):
        args = [
            "--ticket",
            claim["ticket"],
            "--instance",
            instance,
            "--outcome",
            outcome,
            "--summary",
            "Resultado",
        ]
        if evidence:
            args.extend(["--evidence", "Teste independente executado"])
        return self.cmd("report", *args, *extra, expected=expected)

    def test_scope_and_confirmation_before_writing(self):
        self.cmd("start", "--task", "Corrigir cálculo", "--accept", "Total correto", expected=2)
        self.assertFalse(self.state.exists())
        self.start()
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        before = self.state.read_bytes()
        self.start(expected=2)
        self.reserve(expected=2)
        self.reserve("--step", "s2", expected=2)
        self.assertEqual(before, self.state.read_bytes())
        dev = self.reserve("--allow-edit")
        self.code.write_text("depois")
        self.report(dev, "dev", evidence=False, expected=2)
        self.report(dev, "dev", "--evidence", "TOKEN=secreto-falso", expected=2)
        self.assertNotIn("secreto-falso", self.state.read_text())
        self.assertEqual(self.report(dev, "dev")["ready"], ["s2"])
        self.report(dev, "dev2", expected=2)
        test = self.reserve()
        self.assertEqual(test["packet"]["code_access"], "read-only")
        self.assertNotEqual(dev["packet"]["revision"], test["packet"]["revision"])
        self.report(test, "dev", expected=2)
        end = self.report(test, "test")
        self.assertEqual(end["status"], "reported")
        self.assertFalse(end["verified"])
        self.assertNotIn("ticket", str(end))
        self.assertNotIn("result", end["steps"][0])
        self.assertIn("evidence", self.cmd("status", "--details")["steps"][0]["result"])
        self.code.write_text("outra versão")
        self.assertEqual(self.cmd("status")["status"], "stale")

    def test_qa_then_author_then_parallel_independent_checks(self):
        first = self.start("--parallel", "2", task="Corrigir permissões da loja")
        self.assertEqual(first["ready"], ["s1"])
        qa = self.reserve()
        self.assertIn("roteiro", qa["packet"]["responsibility"])
        self.assertEqual(len(qa["packet"]["context"]["responsibilities"]), 1)
        self.report(qa, "roteiro")
        dev = self.reserve("--allow-edit")
        self.assertNotIn("checklist", dev["packet"]["context"])
        self.code.write_text("depois")
        self.assertEqual(self.report(dev, "autor")["ready"], ["s3", "s4"])
        tester = self.reserve("--step", "s3")
        validator = self.reserve("--step", "s4")
        self.assertNotIn("checklist", tester["packet"]["context"])
        self.assertTrue(validator["packet"]["context"]["checklist"])
        self.reserve(expected=2)
        self.report(validator, "roteiro", expected=2)
        self.report(validator, "qa")
        reviewer = self.reserve()
        self.assertEqual(reviewer["packet"]["role"], "reviewer")
        self.assertNotIn("Teste independente", str(reviewer["packet"]))
        self.report(tester, "test")
        self.assertEqual(self.report(reviewer, "rev")["status"], "reported")

    def test_failure_retry_and_cancel_revoke_previous_tickets(self):
        self.start(task="Analisar a loja")
        first = self.reserve()
        self.cmd("retry", "--step", "s1", expected=2)
        self.cmd("retry", "--step", "s1", "--stopped")
        second = self.reserve()
        self.report(first, "old", expected=2)
        self.assertEqual(self.report(second, "new", outcome="failed", evidence=False)["status"], "halted")
        self.reserve(expected=2)
        self.cmd("retry", "--step", "s1")
        third = self.reserve()
        self.report(third, "new", expected=2)
        self.assertEqual(self.report(third, "last")["retried"], 2)

    def test_change_outside_scope_and_read_only_writes_invalidate_evidence(self):
        self.start()
        dev = self.reserve("--allow-edit")
        foreign = self.repo / "outro.txt"
        foreign.write_text("alteração local")
        self.report(dev, "dev", expected=2)
        self.assertEqual(self.cmd("status")["status"], "stale")
        self.assertEqual(foreign.read_text(), "alteração local")
        self.options = ("--team", self.team, "--state", self.lab / "run2.json")
        self.start(task="Analisar frete")
        check = self.reserve()
        self.code.write_text("edição não autorizada")
        self.report(check, "rev", expected=2)
        self.assertTrue(self.cmd("status")["stale_reason"])

    def test_missing_capacity_no_team_substitution_no_scope_escape(self):
        for name in ("../fora", ".env", "privado/id_rsa", "dados/*", "docs", "secrets.txt"):
            self.start("--scope", name, expected=2)
        (self.repo / "alias.py").symlink_to(self.code)
        self.start("--scope", "alias.py", expected=2)
        self.assertFalse(self.state.exists())
        imported = self.lab / "importada.json"
        self.call("init", "--strategy", "import", "--out", imported)
        self.options = ("--team", imported, "--state", self.state)
        self.start(expected=2)
        self.assertFalse(self.state.exists())

    def test_changed_team_protected_state_and_truncated_context(self):
        self.start("--limit", "310")
        self.reserve("--allow-edit", expected=2)
        self.assertEqual(self.cmd("status")["ready"], ["s1"])
        revised = self.lab / "revisada.json"
        self.call(
            "team",
            "refine",
            "--team",
            self.team,
            "--role",
            "dev",
            "--instruction",
            "Outro limite",
            "--out",
            revised,
        )
        self.options = ("--team", revised, "--state", self.state)
        self.cmd("status", expected=2)
        for path in (self.team, self.repo / "state.json", self.codex / "state.json"):
            self.options = ("--team", self.team, "--state", path)
            self.start(expected=2)
        self.assertFalse((self.repo / "state.json").exists())

    def test_existing_profile_needs_explicit_client_attestation(self):
        (self.codex / "agents").mkdir()
        agent = self.codex / "agents" / "backend.toml"
        agent.write_text('name="backend"\ndescription="API"\ndeveloper_instructions="Protegido"\n')
        team = self.lab / "existing.json"
        self.call("init", "--out", team)
        self.options = ("--team", team, "--state", self.state)
        self.start()
        self.reserve("--allow-edit", expected=2)
        self.cmd("dispatch", "--allow-edit", "--agent", "outra", expected=2)
        claim = self.cmd("dispatch", "--allow-edit", "--agent", "backend")
        self.assertEqual(claim["channel"], "client-profile")
        self.assertNotIn("Protegido", str(claim))
        agent.unlink()
        self.report(claim, "dev", expected=2)

    def test_codex_permission_failure_retry_and_success(self):
        self.start()
        with patch("bugnaldo.codex_exec.execute", side_effect=ValueError("Sem cliente.")) as execute:
            self.cmd("codex", "--allow-exec", expected=2)
            self.cmd("codex", "--allow-edit", expected=2)
            execute.assert_not_called()
            result = self.cmd("codex", "--allow-exec", "--allow-edit", expected=1)
            self.assertEqual(result["outcome"], "blocked")
            self.assertEqual(result["status"], "halted")
        self.cmd("retry", "--step", "s1")

        def invoke(repo, packet, timeout):
            self.assertEqual(timeout, 12)
            if packet["role"] == "dev":
                (repo / "loja.py").write_text("novo")
            return {"outcome": "passed", "summary": "Conferido", "evidence": ["Função testada"]}

        with patch("bugnaldo.codex_exec.execute", side_effect=invoke):
            self.assertEqual(
                self.cmd("codex", "--allow-exec", "--allow-edit", "--timeout", 12)["ready"], ["s2"]
            )
            self.assertEqual(self.cmd("codex", "--allow-exec", "--timeout", 12)["status"], "reported")

    def test_status_does_not_trust_arbitrary_files(self):
        self.state.write_text('{"value":"do usuário"}')
        before = self.state.read_bytes()
        self.cmd("status", expected=2)
        self.reserve(expected=2)
        self.assertEqual(self.state.read_bytes(), before)

    @unittest.skipUnless(shutil.which("git"), "requer git")
    def test_git_commit_with_same_files_invalidates_candidate(self):
        def git(*args):
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "-c",
                    "core.hooksPath=/dev/null",
                    *args,
                ],
                cwd=self.repo,
                check=True,
                capture_output=True,
            )

        git("init", "-q")
        git("add", "loja.py")
        git("commit", "-qm", "Exemplo")
        self.start(task="Analisar a regra")
        git("commit", "-q", "--allow-empty", "-m", "Nova base")
        self.assertEqual(self.cmd("status")["status"], "stale")

    def test_two_processes_cannot_both_claim_one_step(self):
        self.start(task="Analisar pedidos")
        args = [
            sys.executable,
            "-B",
            "-m",
            "bugnaldo",
            "run",
            "dispatch",
            "--brief",
            "--repo",
            str(self.repo),
            *map(str, self.options),
            "--json",
        ]
        children = [
            subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)
        ]
        for child in children:
            child.communicate(timeout=15)
        self.assertEqual(sorted(child.returncode for child in children), [0, 2])

    def test_compact_conversation_retains_next_and_keeps_saved_team_complete(self):
        draft = self.lab / "draft.json"
        opts = ("init", "--draft", draft)
        full = self.call(*opts, "--set", "business=Loja de pedidos", "--set", "rules=Somente uma baixa")
        compact = self.call(*opts, "--resume", "--compact")
        self.assertEqual(compact["next"], full["next"])
        self.assertLess(len(json.dumps(compact)), len(json.dumps(full)))
        finished = self.lab / "ready.json"
        answer = self.call(
            *opts,
            "--resume",
            "--compact",
            "--set",
            "knowledge=nenhuma",
            "--set",
            "reuse=independente",
            "--set",
            "mode=equilibrado",
            "--set",
            "required=nenhum",
            "--out",
            finished,
        )
        self.assertNotIn("mission", answer["team"]["roles"][0])
        self.assertIn("mission", json.loads(finished.read_text())["roles"][0])
        revised = self.call(
            "team",
            "refine",
            "--team",
            finished,
            "--role",
            "qa",
            "--mission",
            "Conferir cancelamentos",
            "--dry-run",
            "--compact",
        )
        self.assertNotIn("team", revised)
        self.assertEqual(revised["changes"][0]["after"], "Conferir cancelamentos")
