"""Testes de integração do lote em repositórios Git efêmeros."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from bugnaldo import codex_exec
from bugnaldo.cli import main

ROOT = Path(__file__).resolve().parents[1]
PASSED = {"outcome": "passed", "summary": "Teste local", "evidence": ["Comportamento conferido"]}
COUNTS = {"input_tokens": 32, "output_tokens": 8}


@unittest.skipUnless(shutil.which("git"), "Requer Git")
class BatchFixture(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="lote local ")))
        home = self.lab / "home"
        home.mkdir()
        env = {
            "HOME": str(home),
            "CODEX_HOME": str(home / ".codex"),
            "PATH": os.defpath,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.repo = self.lab / "origem"
        self.repo.mkdir()
        self.root = self.lab / "lote"
        self.manifest = self.lab / "manifest.json"
        self.team = self.lab / "team.json"
        self.git("init", "-q", "--template=", "-b", "main")
        for path in ("a.py", "b.py", "c.py"):
            (self.repo / path).write_text("saldo = 1\n")
        (self.repo / "notas.md").write_text("Saldo dos pedidos.\n\n" + "Entrega em dois dias. " * 55)
        self.commit()
        self.cli(
            "init",
            "--out",
            self.team,
            "--set",
            "business=Loja",
            "--set",
            "rules=Validar estoque",
            "--set",
            "knowledge=notas.md",
            "--set",
            "readers=dev",
            "--set",
            "reuse=independent",
            "--set",
            "mode=balanced",
            "--set",
            "required=-",
        )
        self.tasks = [
            {"id": key, "task": "Corrigir saldo", "scope": [key + ".py"], "accept": ["Saldo igual a 2"]}
            for key in "abc"
        ]

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.repo, *args], stderr=subprocess.PIPE).strip()

    def commit(self):
        self.git("add", ".")
        self.git(
            "-c", "user.name=Laboratório", "-c", "user.email=test@example.invalid", "commit", "-qm", "Ensaio"
        )

    def cli(self, *args, code=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            params = list(map(str, args))
            pos = params.index("--") if "--" in params else len(params)
            params[pos:pos] = ["--repo", str(self.repo), "--json"]
            rc = main(params)
        self.assertEqual(rc, code, stream.getvalue())
        return json.loads(stream.getvalue())

    def batch(self, op, *args, code=0):
        paths = [] if op == "plan" else ["--dir", self.root]
        if op in ("start", "plan"):
            self.manifest.write_text(json.dumps({"tasks": self.tasks}))
            paths.extend(["--manifest", self.manifest])
        return self.cli("batch", op, "--team", self.team, *paths, *args, code=code)

    def dispatch(self, key, *args, code=0):
        return self.batch("dispatch", "--id", key, "--brief", *args, code=code)

    def report(self, claim, name, *args, code=0):
        return self.batch(
            "report",
            "--id",
            claim["id"],
            "--ticket",
            claim["ticket"],
            "--instance",
            name,
            "--outcome",
            "passed",
            "--summary",
            "Simulação",
            "--evidence",
            "Conferência local",
            *args,
            code=code,
        )

    def tree(self, key):
        return self.root / "trees" / key


class BatchTests(BatchFixture):
    def test_conflicts_at_plan_include_reads_and_prevent_any_directory_creation(self):
        self.tasks[1]["scope"] = ["a.py"]
        self.tasks[2]["scope"] = ["notas.md"]
        plan = self.batch("plan")
        self.assertEqual({row["kind"] for row in plan["conflicts"]}, {"write_read", "write_write"})
        self.assertEqual(plan["status"], "conflict")
        self.assertEqual(plan["ready"], [])
        self.assertFalse(self.root.exists())
        self.batch("start", code=2)
        self.assertFalse(self.root.exists())

    def test_manual_handoff_global_cap_dependencies_and_stale_descendants(self):
        self.tasks[2]["depends_on"] = ["a"]
        original = self.git("worktree", "list", "--porcelain")
        (self.repo / "b.py").write_text("mudança local")
        self.git("add", "b.py")
        (self.repo / "nao-rastreado").write_text("preservar")
        index = (self.repo / ".git/index").read_bytes()
        self.assertEqual(self.batch("start")["ready"], ["a", "b"])
        self.dispatch("a", code=2)
        a = self.dispatch("a", "--allow-edit")
        b = self.dispatch("b", "--allow-edit", "--full-context")
        self.assertNotIn("optimization", b)
        self.assertNotIn("optimization", a["packet"]["context"])
        self.assertEqual(a["optimization"]["selection"], "focused")
        self.assertEqual(a["worktree"], str(self.tree("a")))
        self.assertFalse((self.tree("b") / "nao-rastreado").exists())
        self.assertEqual((self.tree("b") / "b.py").read_text(), "saldo = 1\n")
        self.assertFalse(self.batch("status")["ready"])
        self.dispatch("c", "--allow-edit", code=2)
        (self.tree("a") / "a.py").write_text("saldo = 2\n")
        self.report(dict(a, id="b"), "dev-a", code=2)
        self.report(a, "dev-a")
        self.report(b, "dev-a", code=2)
        self.report(a, "outra", code=2)
        self.assertEqual(self.batch("status")["ready"], ["a"])
        check = self.dispatch("a")
        self.assertEqual(check["packet"]["context"]["reads"], 0)
        self.assertEqual(self.report(check, "tester-a")["ready"], ["c"])
        self.report(b, "dev-b")
        (self.tree("a") / "a.py").write_text("saldo = 3\n")
        view = self.batch("status", "--details")
        self.assertEqual([item["status"] for item in view["tasks"]], ["stale", "pending", "stale"])
        self.assertNotIn("execution", view["tasks"][0])
        self.assertEqual(view["ready"], ["b"])
        self.assertEqual(self.git("worktree", "list", "--porcelain"), original)
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)
        self.assertEqual((self.repo / "b.py").read_text(), "mudança local")
        self.assertEqual((self.repo / "nao-rastreado").read_text(), "preservar")

    def test_one_slot_is_atomic_between_processes_and_retry_invalidates_previous_ticket(self):
        self.batch("start", "--parallel", "1")
        args = [
            sys.executable,
            "-B",
            "-m",
            "bugnaldo",
            "batch",
            "dispatch",
            "--repo",
            self.repo,
            "--team",
            self.team,
            "--dir",
            self.root,
            "--id",
            "a",
            "--brief",
            "--allow-edit",
            "--json",
        ]

        def launch(_):
            return subprocess.run(args, cwd=ROOT, capture_output=True, timeout=20)

        with ThreadPoolExecutor(2) as pool:
            procs = list(pool.map(launch, range(2)))
        self.assertEqual(sorted(p.returncode for p in procs), [0, 2])
        previous = json.loads(next(p.stdout for p in procs if p.returncode == 0))
        self.assertEqual(self.batch("status")["running"], ["a"])
        self.batch("retry", "--id", "a", "--step", "s1", code=2)
        self.batch("retry", "--id", "a", "--step", "s1", "--stopped")
        self.report(previous, "tarde", code=2)
        self.assertNotEqual(previous["ticket"], self.dispatch("a", "--allow-edit")["ticket"])

    def test_parallel_codex_real_overlap_one_round_per_invocation_and_usage(self):
        self.batch("start", "--parallel", "3")
        barrier = threading.Barrier(3, timeout=10)

        def execute(repo, packet, timeout):
            self.assertEqual(timeout, 15)
            self.assertEqual(packet["scope"], [repo.name + ".py"])
            barrier.wait()
            if packet["code_access"] == "scoped-edit":
                (repo / packet["scope"][0]).write_text("saldo = 2\n")
            return dict(PASSED, usage=COUNTS)

        with patch.object(codex_exec, "execute", side_effect=execute) as call:
            self.batch("codex", "--allow-edit", code=2)
            self.batch("codex", "--allow-exec", code=2)
            call.assert_not_called()
            first = self.batch("codex", "--timeout", "15", "--allow-exec", "--allow-edit")
            self.assertEqual(first["ready"], ["a", "b", "c"])
            self.assertEqual(call.call_count, 3)
            second = self.batch("codex", "--timeout", "15", "--allow-exec")
            self.assertEqual(call.call_count, 6)
            self.assertEqual(second["status"], "reported")
            self.assertFalse(second["verified"])
        for item in self.batch("status", "--details")["tasks"]:
            self.assertEqual(item["usage"]["totals"]["total_tokens"], 80)
            self.assertEqual(item["usage"]["details"][0]["optimization"]["selection"], "focused")
            self.assertEqual(item["changed"], [item["id"] + ".py"])
            self.assertEqual((self.repo / item["changed"][0]).read_text(), "saldo = 1\n")

    def test_runtime_conflict_rejects_evidence_but_preserves_usage_and_independent_task(self):
        self.batch("start")

        def execute(repo, packet, timeout):
            if repo.name == "a":
                (repo / "b.py").write_text("fora do escopo\n")
            return dict(PASSED, usage=COUNTS)

        with patch.object(codex_exec, "execute", side_effect=execute):
            data = self.batch("codex", "--allow-exec", "--allow-edit", code=1)
        self.assertEqual(data["status"], "stale")
        self.assertEqual(data["ready"], ["c"])
        self.assertEqual(data["running"], [])
        self.assertEqual({row["kind"] for row in data["conflicts"]}, {"out_of_scope", "write_write"})
        for row in self.batch("status", "--details")["tasks"][:2]:
            self.assertEqual(row["usage"]["totals"]["total_tokens"], 40)
            self.assertNotIn("execution", row)
        self.assertNotIn("Comportamento conferido", (self.root / "run-a.json").read_text())
        self.assertTrue((self.tree("a") / "b.py").exists())

    def test_client_failure_does_not_erase_other_results_and_can_retry(self):
        self.batch("start")

        def execute(repo, packet, timeout):
            if repo.name == "b":
                raise codex_exec.CodexExecutionError("Falha sintética.", COUNTS)
            return PASSED

        with patch.object(codex_exec, "execute", side_effect=execute):
            data = self.batch("codex", "--allow-exec", "--allow-edit", code=1)
        self.assertEqual(data["status"], "blocked")
        self.assertEqual(data["ready"], ["a", "c"])
        self.assertEqual(data["results"]["b"]["outcome"], "blocked")
        self.batch("retry", "--id", "b", "--step", "s1")
        self.assertEqual(self.batch("status")["ready"], ["a", "b"])

    def test_rejects_existing_lab_and_active_home_and_guards_state(self):
        self.root.mkdir()
        (self.root / "keep").write_text("preservar")
        self.batch("start", code=2)
        self.assertEqual((self.root / "keep").read_text(), "preservar")
        for dest in (
            self.repo / "lote",
            Path(os.environ["CODEX_HOME"]) / "lote",
            self.lab / ".agents" / "lote",
        ):
            self.root = dest
            self.batch("start", code=2)
            self.assertFalse(dest.exists())
        self.root = self.lab / "novo"
        self.batch("start")
        path = self.root / "batch.json"
        doc = json.loads(path.read_text())
        doc["parallel"] = 99
        path.write_text(json.dumps(doc))
        self.dispatch("a", "--allow-edit", code=2)

    def test_head_change_during_wave_prevents_approval(self):
        self.batch("start")

        def execute(repo, packet, timeout):
            (self.repo / "nova.py").write_text("HEAD diferente")
            self.commit()
            return dict(PASSED, usage=COUNTS)

        with patch.object(codex_exec, "execute", side_effect=execute):
            data = self.batch("codex", "--allow-exec", "--allow-edit", "--id", "a", code=1)
        self.assertEqual(data["status"], "stale")
        self.assertEqual(data["ready"], [])
        self.assertNotIn("Comportamento conferido", (self.root / "run-a.json").read_text())
        self.dispatch("b", "--allow-edit", code=2)

    def test_stage_change_with_identical_working_file_invalidates_the_report(self):
        self.batch("start")
        claim = self.dispatch("a", "--allow-edit")
        path = self.tree("a") / "a.py"
        path.write_text("saldo = 2")
        self.report(claim, "dev")
        path.write_text("saldo = 999")
        subprocess.run(["git", "-C", self.tree("a"), "add", "a.py"], check=True)
        path.write_text("saldo = 2")
        status = self.batch("status")
        self.assertEqual(status["tasks"][0]["status"], "stale")
        self.assertEqual(status["ready"], ["b", "c"])

    def test_stopped_client_releases_slot_after_conflict_without_approving_stale_evidence(self):
        self.batch("start", "--parallel", "1")
        claim = self.dispatch("a", "--allow-edit")
        (self.tree("a") / "b.py").write_text("fora do escopo")
        self.report(claim, "dev", code=2)
        self.assertEqual(self.batch("status")["ready"], [])
        view = self.batch(
            "report",
            "--ticket",
            claim["ticket"],
            "--instance",
            "dev",
            "--id",
            "a",
            "--outcome",
            "blocked",
            "--summary",
            "Instância interrompida",
        )
        self.assertEqual(view["ready"], ["c"])
        self.assertEqual(view["tasks"][0]["status"], "stale")

    def test_single_run_auto_budget_and_audit_do_not_load_extra_fields_into_packet(self):
        args = ("--team", self.team, "--state", self.lab / "solo.json")
        self.cli(
            "run",
            "start",
            *args,
            "--task",
            "Corrigir saldo",
            "--accept",
            "Conferir o saldo",
            "--scope",
            "a.py",
        )
        claim = self.cli("run", "dispatch", *args, "--auto-context", "--brief", "--allow-edit")
        context = claim["packet"]["context"]
        encoded = json.dumps(context, ensure_ascii=False, separators=(",", ":")).encode()
        self.assertEqual(claim["optimization"]["focused_bytes"], len(encoded))
        self.assertNotIn("optimization", context)
        self.assertNotIn("selection", context)

    def test_missing_tree_is_localized(self):
        self.batch("start")
        self.tree("a").rename(self.root / "preservada")
        data = self.batch("status", "--details")
        self.assertEqual(data["tasks"][0]["status"], "stale")
        self.assertEqual(data["ready"], ["b", "c"])
        self.dispatch("b", "--allow-edit")
