"""Da revisão estática à nova tentativa no mesmo lote, sem tocar na origem."""

import contextlib
import io
import json
import os
from pathlib import Path
from unittest.mock import patch

from bugnaldo import checks, codex_exec, rework
from bugnaldo.cli import main
from tests.test_batch import BatchFixture, COUNTS, PASSED


class DeliveryTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.tasks = self.tasks[:2]
        (self.repo / "test_shop.py").write_text(
            "import unittest, a, b\nclass T(unittest.TestCase):\n"
            "    def test_saldo(self): self.assertGreater(a.saldo + b.saldo, 0)\n"
        )
        self.commit()
        (self.repo / "a.py").write_text("# edição sem commit\n")
        self.git("add", "a.py")
        (self.repo / "pendente").write_text("rascunho")
        self.snapshot = self.source()

    def source(self):
        return {
            file.relative_to(self.repo): file.read_bytes() for file in self.repo.rglob("*") if file.is_file()
        }

    def finish(self, **values):
        def worker(repo, packet, timeout):
            if packet["code_access"] == "scoped-edit":
                (repo / (repo.name + ".py")).write_text(values.get(repo.name, "saldo = 2\n"))
            return dict(PASSED, usage=COUNTS)

        self.batch("start")
        with patch.object(codex_exec, "execute", side_effect=worker):
            for _ in range(6):
                status = self.batch("codex", "--allow-exec", "--allow-edit")
                if status["status"] == "reported":
                    return
        self.fail("O lote não concluiu")

    def check(self, *params, argv=None, code=0):
        if argv is None:
            argv = ["python3", "-B", "-m", "unittest", "discover"]
        args = [
            "batch",
            "test",
            "--repo",
            self.repo,
            "--team",
            self.team,
            "--dir",
            self.root,
            "--json",
            *params,
            "--",
            *argv,
        ]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = main(list(map(str, args)))
        self.assertEqual(rc, code, out.getvalue())
        return json.loads(out.getvalue())

    def require_runner(self):
        capability = checks.run_once(self.repo, ["python3", "-B", "-c", "pass"], 5)
        if capability.get("reason") == "write_protection_unavailable":
            self.skipTest("Landlock e setpriv indisponíveis.")
        self.assertEqual(capability["status"], "passed")

    def test_integrates_only_after_reports_revalidates_candidate_and_preserves_dirty_origin(self):
        self.require_runner()
        self.finish()
        before = [(self.tree(k) / (k + ".py")).read_bytes() for k in "ab"]
        review = self.batch("review")
        self.assertTrue(review["eligible"])
        self.assertEqual(len(review["review"]["files"]), 2)
        self.assertFalse((self.root / "candidates").exists())
        self.batch("integrate", "--expect", "0" * 64, code=2)
        result = self.batch("integrate", "--expect", review["revision"])
        self.assertFalse(result["verified"])
        tree = Path(result["combined"]["worktree"])
        self.assertEqual(tree, Path(self.batch("integrate")["combined"]["worktree"]))
        self.assertEqual([(tree / (k + ".py")).read_bytes() for k in "ab"], before)
        self.assertFalse((tree / "pendente").exists())
        self.check(code=2)
        data = self.check("--allow-exec", "--expect", review["revision"])
        self.assertEqual(data["status"], "passed")
        self.assertTrue(data["tests_passed"])
        self.assertFalse(data["verified"])
        self.assertEqual([(self.tree(k) / (k + ".py")).read_bytes() for k in "ab"], before)
        self.assertEqual(self.source(), self.snapshot)
        self.assertTrue(self.batch("status", "--details")["combined"]["tests_passed"])
        (tree / "novo.txt").write_text("alteração posterior")
        self.assertEqual(self.batch("status", "--details")["combined"]["status"], "stale")
        with patch.object(checks, "compare") as proc:
            self.check("--allow-exec", code=2)
            proc.assert_not_called()
        self.batch("integrate", code=2)
        self.assertEqual((tree / "novo.txt").read_text(), "alteração posterior")

    def test_prevents_incomplete_or_stale_handoff(self):
        self.batch("start")
        self.batch("integrate", code=2)
        self.check("--allow-exec", code=2)
        claim = self.dispatch("a", "--allow-edit")
        self.batch("review", code=2)
        self.report(claim, "dev")
        (self.tree("a") / "a.py").write_text("saldo = 10\n")
        self.batch("review", code=2)
        self.batch("rework", "--apply", "--id", "a", "--reason", "ambíguo", code=2)
        self.assertFalse((self.root / "candidates").exists())

    def test_static_blockers_route_to_owner_without_leaking_credentials(self):
        self.finish(a="def teste(:\n    return 0\n", b="senha = 'conteudo-sintetico'\n")
        result = self.batch("integrate", code=1)
        self.assertEqual(result["review"]["blocked_tasks"], ["a", "b"])
        self.assertNotIn("conteudo-sintetico", str(result))
        self.assertFalse((self.root / "candidates").exists())
        originals = [(self.root / f"run-{key}.json").read_bytes() for key in "ab"]
        preview = self.batch("rework")
        self.assertEqual(preview["targets"], ["a", "b"])
        self.assertEqual([(self.root / f"run-{key}.json").read_bytes() for key in "ab"], originals)
        applied = self.batch("rework", "--apply", "--expect", preview["revision"])
        self.assertEqual(applied["status"], "reopened")
        self.assertNotIn("conteudo-sintetico", str(applied))
        claim = self.dispatch("a", "--allow-edit")
        self.assertIn("python-syntax", str(claim["packet"]["context"]["instructions"]))
        (self.tree("a") / "a.py").write_text("saldo = 12\n")
        self.report(claim, "nova")
        validation = self.dispatch("a")
        self.assertNotIn("python-syntax", str(validation))

    def test_real_regression_with_probes_retains_other_task_and_requires_fresh_validation(self):
        self.require_runner()
        self.finish(a="saldo = -10\n")
        initial = self.batch("integrate")
        old = Path(initial["combined"]["worktree"])
        other = (self.root / "run-b.json").read_bytes()
        result = self.check("--allow-exec", "--diagnose", code=1)
        self.assertEqual(result["status"], "regression")
        self.assertEqual(
            result["comparison"]["probes"],
            [{"without": "a", "status": "passed"}, {"without": "b", "status": "failed"}],
        )
        proposal = self.batch("rework")
        self.batch("rework", "--apply", "--proposal", "antiga", code=2)
        repair = self.batch("rework", "--apply", "--proposal", proposal["proposal"])
        self.assertEqual(repair["reopen"], {"a": ["s1", "s2"]})
        self.assertEqual(self.batch("status")["ready"], ["a"])
        self.assertEqual((self.root / "run-b.json").read_bytes(), other)
        claim = self.dispatch("a", "--allow-edit")
        self.assertIn("passou sem esta tarefa", str(claim["packet"]))
        (self.tree("a") / "a.py").write_text("saldo = 5\n")
        self.report(claim, "segunda")
        self.batch("integrate", code=2)
        self.report(self.dispatch("a"), "segundo-teste")
        self.check("--allow-exec", code=2)
        self.batch("integrate", "--expect", initial["revision"], code=2)
        second = self.batch("integrate")
        self.assertNotEqual(second["revision"], initial["revision"])
        self.assertEqual(second["combined"]["attempts"], 0)
        self.assertNotEqual(Path(second["combined"]["worktree"]), old)
        self.assertEqual((old / "a.py").read_text(), "saldo = -10\n")
        self.assertTrue(self.check("--allow-exec")["tests_passed"])
        usage = self.batch("status", "--details")["tasks"][0]["usage"]
        self.assertEqual(usage["attempts"], 4)
        self.assertEqual(usage["observed_tokens"], 80)
        self.assertEqual(self.source(), self.snapshot)

    def test_inconclusive_does_not_assign_blame_or_disappear_after_a_different_command(self):
        self.require_runner()
        self.finish()
        candidate = self.batch("integrate")
        failure = self.check(
            "--allow-exec", "--diagnose", argv=["python3", "-c", "raise RuntimeError('privado')"], code=1
        )
        self.assertEqual(failure["status"], "inconclusive")
        self.assertEqual(failure["comparison"]["probes"], [])
        self.assertNotIn("privado", str(failure))
        self.assertFalse(self.check("--allow-exec", code=1)["tests_passed"])
        self.assertEqual(self.batch("rework")["targets"], [])
        self.batch("rework", "--id", "a", "--apply", code=2)
        plan = self.batch("rework", "--id", "a", "--reason", "Ajustar tratamento do saldo")
        self.assertEqual(plan["targets"], ["a"])
        receipt = next((self.root / "candidates" / candidate["revision"]).glob("receipt.json"))
        self.assertNotIn("privado", receipt.read_text())

    def test_validates_again_after_command_and_rejects_mutated_worktree(self):
        self.finish()
        self.batch("integrate")

        def race(*args):
            (self.tree("b") / "b.py").write_text("saldo = 60\n")
            return {
                "base": {"status": "passed"},
                "candidate": {"status": "passed"},
                "classification": "passed",
            }

        with patch.object(checks, "compare", side_effect=race):
            self.check("--allow-exec", code=2)
        self.assertFalse(json.loads(next(self.root.rglob("receipt.json")).read_text())["runs"])

    def test_reopens_dependent_checks_only_and_resumes_interruption(self):
        self.tasks[1]["depends_on"] = ["a"]
        self.finish(a="def broken(:\n")
        preview = self.batch("rework")
        self.assertEqual(preview["reopen"], {"a": ["s1", "s2"], "b": ["s2"]})
        replace = os.replace

        def interrupted(source, target, *args, **kwargs):
            if Path(target).name == "run-b.json":
                raise OSError("Interrupção")
            return replace(source, target, *args, **kwargs)

        with patch.object(rework.os, "replace", side_effect=interrupted):
            self.batch("rework", "--apply", code=2)
        self.batch("status", code=2)
        self.batch("rework", "--resume")
        view = self.batch("status", "--details")
        self.assertEqual(view["ready"], ["a"])
        self.assertEqual(view["tasks"][1]["execution"]["steps"][0]["status"], "passed")
        self.assertEqual(view["tasks"][1]["execution"]["steps"][1]["status"], "pending")

    def test_failed_tester_can_route_back_to_the_author(self):
        self.tasks = self.tasks[:1]
        self.batch("start")
        dev = self.dispatch("a", "--allow-edit")
        (self.tree("a") / "a.py").write_text("saldo = 3\n")
        self.report(dev, "autor")
        check = self.dispatch("a")
        self.batch(
            "report",
            "--id",
            "a",
            "--ticket",
            check["ticket"],
            "--instance",
            "tester",
            "--outcome",
            "failed",
            "--summary",
            "Saldo incorreto",
        )
        proposal = self.batch("rework", "--apply")
        self.assertEqual(proposal["targets"], ["a"])
        self.assertEqual(self.batch("status")["ready"], ["a"])
        self.assertEqual((self.tree("a") / "a.py").read_text(), "saldo = 3\n")
