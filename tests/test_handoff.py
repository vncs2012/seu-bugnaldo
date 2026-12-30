"""Ensaios ponta a ponta da entrega assistida em um lote descartável."""

import contextlib
import io
import json
from pathlib import Path
from unittest.mock import patch

from bugnaldo import checks, codex_exec
from bugnaldo.cli import main
from tests.test_batch import BatchFixture

USAGE = {"input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 30}
RATES = ["--rates", "2", "1", "10"]
OK = "a [1] passed a.py:1 — O saldo inicial passou a ser 2."
BAD = "a [1] failed a.py:1 — O saldo está incorreto."


class HandoffTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.tasks = self.tasks[:1]
        self.out = self.lab / "correção.patch"
        self.counts = self.lab / "contadores.json"
        self.counts.write_text(json.dumps(USAGE))
        (self.repo / "b.py").write_text("# rascunho no índice\n")
        self.git("add", "b.py")
        (self.repo / "b.py").write_text("# e outro rascunho fora do índice\n")
        (self.repo / "local").write_text("anotação local")
        self.original = self.snapshot()
        self.batch("start")

    def snapshot(self):
        return {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}

    def implement(self, key="a", value=2, attempt=1):
        for role in ("dev", "tester"):
            claim = self.dispatch(key, *(["--allow-edit"] if role == "dev" else []))
            if role == "dev":
                (self.tree(key) / f"{key}.py").write_text(f"saldo = {value}\n")
            self.report(claim, f"{role}-{key}-{attempt}", "--usage-file", self.counts)

    def compare(self, status="passed"):
        command = [
            "batch",
            "test",
            "--repo",
            self.repo,
            "--team",
            self.team,
            "--dir",
            self.root,
            "--json",
            "--allow-exec",
            "--",
            "python3",
            "-B",
            "-m",
            "unittest",
        ]
        result = {
            "base": {"status": "passed"},
            "candidate": {"status": "passed", "locations": []},
            "classification": status,
        }
        # O executor real é exercitado em test_delivery e no exemplo público.
        with patch.object(checks, "compare", return_value=result), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(list(map(str, command))), 0 if status == "passed" else 1)

    def ready(self, value=2):
        self.implement(value=value)
        candidate = self.batch("integrate")
        self.compare()
        return candidate

    def dispatch_review(self):
        return self.batch("ai-review", "--dispatch")

    def reply(self, claim, instance="outra", evidence=OK, *, outcome="passed", code=0):
        return self.batch(
            "ai-report",
            "--ticket",
            claim["ticket"],
            "--instance",
            instance,
            "--outcome",
            outcome,
            "--summary",
            "Leitura da cópia",
            "--evidence",
            evidence,
            "--usage-file",
            self.counts,
            code=code,
        )

    def deliver(self, *args, code=0, out=None):
        return self.batch("deliver", "--out", out or self.out, *args, code=code)

    def test_preview_export_check_and_no_overwrite(self):
        candidate = self.ready()
        self.deliver(code=2)
        claim = self.dispatch_review()
        self.assertNotEqual(claim["worktree"], candidate["combined"]["worktree"])
        self.assertNotIn("Simulação", str(claim["packet"]))
        self.assertNotIn("dev-a-1", str(claim["packet"]))
        self.assertNotIn("rascunho", str(claim["packet"]))
        self.assertEqual(claim["packet"]["code_access"], "read-only")
        self.reply(claim)
        preview = self.deliver()
        self.assertEqual(preview["status"], "preview")
        self.assertFalse(self.out.exists())
        self.deliver("--approve", "errada", code=2)
        self.deliver("--approve", preview["proposal"], out=self.lab / "outro.patch", code=2)
        self.assertFalse((self.lab / "outro.patch").exists())
        receipt = self.deliver("--approve", preview["proposal"])
        self.assertEqual(receipt["status"], "exported")
        self.assertFalse(receipt["applied"])
        self.assertEqual(receipt["sha256"], preview["sha256"])
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.deliver("--check")["status"], "checked")
        self.assertEqual(self.snapshot(), self.original)
        self.git("apply", "--check", self.out)
        self.assertIn("+saldo = 2", self.out.read_text())
        self.assertNotIn("rascunho", self.out.read_text())
        self.out.write_text("conteúdo do usuário")
        self.deliver("--check", code=2)
        self.deliver("--approve", preview["proposal"], code=2)
        self.assertEqual(self.out.read_text(), "conteúdo do usuário")

    def test_no_review_or_export_without_combined_tests(self):
        self.implement()
        self.batch("ai-review", "--dispatch", code=2)
        self.batch("integrate")
        with patch.object(codex_exec, "execute") as execute:
            self.batch("ai-review", "--allow-exec", code=2)
            self.compare("inconclusive")
            self.batch("ai-review", "--allow-exec", code=2)
            execute.assert_not_called()
        self.deliver(code=2)
        self.assertFalse(self.out.exists())

    def test_rejects_duplicate_instance_malformed_report_replay_and_concurrent_review(self):
        self.ready()
        claim = self.dispatch_review()
        self.batch("ai-review", "--dispatch", code=2)
        self.batch("ai-review", "--allow-exec", code=2)
        self.reply(claim, "dev-a-1", code=2)
        self.reply(claim, "tester-a-1", code=2)
        self.reply(claim, evidence="Sem evidências", code=2)
        self.reply(claim, evidence=OK.replace("a.py:1", "a.py:12"), code=2)
        self.batch("rework", "--apply", "--id", "a", "--reason", "Ajustar", code=2)
        self.reply(claim)
        self.reply(claim, "nova", code=2)
        second = self.dispatch_review()
        self.reply(second, code=2)
        self.batch("ai-review", "--stopped", second["ticket"], "--expect", "vencida", code=2)
        self.batch("ai-review", "--stopped", claim["ticket"], code=2)
        self.batch("ai-review", "--stopped", second["ticket"], code=1)
        self.deliver(code=2)
        costs = self.batch("costs", *RATES)
        self.assertEqual(costs["total"]["coverage"], "partial")
        self.assertIsNone(costs["total"]["estimated_cost"])
        self.assertEqual(costs["total"]["observed_cost"], "0.00144")
        short = self.batch("costs", *RATES, "--compact")
        self.assertEqual(short["total"]["observed_cost"], "0.00144")
        self.assertEqual(short["total"]["coverage"], "partial")
        self.assertIsNone(short["total"]["estimated_cost"])
        self.assertLess(len(json.dumps(short)), len(json.dumps(costs)) // 2)

    def test_failed_review_routes_to_rework_and_preserves_full_cost(self):
        initial = self.ready(value=5)
        self.reply(self.dispatch_review(), evidence=BAD, outcome="failed", code=1)
        self.deliver(code=2)
        plan = self.batch("rework")
        self.assertEqual(plan["targets"], ["a"])
        self.assertNotIn("incorreto", str(plan["notes"]))
        self.batch("rework", "--apply", "--proposal", plan["proposal"])
        self.assertFalse(self.batch("status", "--details")["ai_review"]["current"])
        self.implement(attempt=2)
        changed = self.batch("integrate")
        self.assertNotEqual(initial["revision"], changed["revision"])
        self.compare()
        self.deliver(code=2)
        second = self.dispatch_review()
        self.reply(second, "dev-a-1", code=2)
        self.reply(second, "novo-parecer")
        self.assertTrue(self.batch("status", "--details")["ai_review"]["current"])
        self.deliver()
        report = self.batch("costs", *RATES, "--details")
        self.assertEqual(report["tasks"][0]["subtotal"]["attempts"], 4)
        self.assertEqual(report["tasks"][0]["rework"]["estimated_cost"], "0.00096")
        self.assertEqual(report["shared_reviews"]["subtotal"]["attempts"], 2)
        self.assertEqual(report["shared_reviews"]["additional"]["attempts"], 1)
        self.assertEqual(report["total"]["estimated_cost"], "0.00288")
        self.assertEqual(report["total"]["observed_tokens"], 780)
        self.assertNotIn("Leitura da cópia", str(report))
        self.assertEqual(self.snapshot(), self.original)

    def test_test_rerun_invalidates_preview_and_target_changes_prevent_export(self):
        self.ready()
        self.reply(self.dispatch_review())
        preview = self.deliver()
        self.compare()
        self.deliver("--approve", preview["proposal"], code=2)
        proposal = self.deliver()["proposal"]
        (self.repo / "a.py").write_text("# meu trabalho\n")
        self.deliver("--approve", proposal, code=2)
        self.assertFalse(self.out.exists())
        self.assertEqual((self.repo / "a.py").read_text(), "# meu trabalho\n")

    def test_refuses_unsafe_destinations_and_stale_candidate(self):
        candidate = self.ready()
        self.reply(self.dispatch_review())
        proposal = self.deliver()["proposal"]
        link = self.lab / "link.patch"
        link.symlink_to(self.repo / "a.py")
        for path in (
            link,
            self.repo / "a.patch",
            self.root / "b.patch",
            self.lab / "home/.codex/c.patch",
            self.lab / "novo.txt",
        ):
            self.deliver(out=path, code=2)
        (Path(candidate["combined"]["worktree"]) / "a.py").write_text("saldo = 80\n")
        self.deliver("--approve", proposal, code=2)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.snapshot(), self.original)

    def test_direct_reviewer_refuses_global_instructions_before_reservation(self):
        self.ready()
        home = self.lab / "home/.codex"
        home.mkdir(exist_ok=True)
        with patch.object(codex_exec, "execute") as call:
            for filename in ("AGENTS.md", "AGENTS.override.md"):
                path = home / filename
                path.write_text("marcador sintético")
                err = self.batch("ai-review", "--allow-exec", code=2)
                self.assertIn("--dispatch", err["error"])
                self.assertNotIn("marcador sintético", str(err))
                path.unlink()
            call.assert_not_called()
        self.assertEqual(self.batch("costs")["shared_reviews"]["subtotal"]["attempts"], 0)
        (home / "AGENTS.md").write_text("marcador sintético")
        claim = self.dispatch_review()
        self.assertNotIn("marcador sintético", str(claim))
        self.reply(claim)

    def test_changed_copy_cannot_approve_but_keeps_usage(self):
        self.ready()
        claim = self.dispatch_review()
        (Path(claim["worktree"]) / "a.py").write_text("saldo = 8\n")
        self.assertEqual(self.reply(claim, code=1)["status"], "blocked")
        self.deliver(code=2)
        self.assertEqual(self.batch("costs")["total"]["observed_tokens"], 390)

    def test_cli_reviewer_read_only_ephemeral_usage_and_failed_provider(self):
        self.ready()
        dirs = []

        def reviewer(repo, packet, timeout):
            dirs.append(repo)
            self.assertEqual(packet["scope"], [])
            self.assertEqual(packet["code_access"], "read-only")
            self.assertEqual(timeout, 8)
            self.assertNotIn("Simulação", str(packet))
            self.assertEqual((repo / "a.py").read_text(), "saldo = 2\n")
            self.assertFalse((repo / "local").exists())
            return {"outcome": "passed", "evidence": [OK], "summary": "Coberto", "usage": USAGE}

        with patch.object(codex_exec, "execute", side_effect=reviewer):
            result = self.batch("ai-review", "--allow-exec", "--timeout", 8)
        self.assertEqual(result["status"], "passed")
        self.assertFalse(dirs[0].exists())
        self.deliver()
        with patch.object(
            codex_exec, "execute", side_effect=codex_exec.CodexExecutionError("Interrupção", USAGE)
        ):
            result = self.batch("ai-review", "--allow-exec", code=1)
        self.assertEqual(result["status"], "blocked")
        self.deliver(code=2)
        report = self.batch("costs", *RATES)
        self.assertEqual(report["shared_reviews"]["subtotal"]["origins"], ["codex-exec"])
        self.assertEqual(report["total"]["observed_tokens"], 520)

    def test_review_race_or_invalid_response_retains_charge_without_approval(self):
        self.ready()

        def race(repo, packet, timeout):
            (self.tree("a") / "a.py").write_text("saldo = 300\n")
            return {"outcome": "passed", "summary": "Conferido", "evidence": [OK], "usage": USAGE}

        with patch.object(codex_exec, "execute", side_effect=race):
            result = self.batch("ai-review", "--allow-exec", code=1)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.batch("costs")["total"]["observed_tokens"], 390)
        self.deliver(code=2)
