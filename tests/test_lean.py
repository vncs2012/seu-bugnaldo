import contextlib
import io
import json
import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from bugnaldo import orchestration, planning
from tests.test_planning import team


class LeanPlanningTests(unittest.TestCase):
    def setUp(self):
        self.project = team()
        self.task = "Corrigir ortografia no README"
        self.accept = ["Corrigir a frase inicial"]
        self.scope = ["README.md"]

    def plan(self, **options):
        return planning.plan(
            self.project,
            options.pop("task", self.task),
            options.pop("accept", self.accept),
            **{"lean": True, "scope": self.scope, **options},
        )

    def test_single_editor_performs_autotest(self):
        standard = self.plan(lean=False)
        lean = self.plan()
        self.assertNotIn("lean", standard)
        self.assertEqual(standard["roles"], ["redatora", "revisora"])
        self.assertTrue(lean["lean"]["applied"])
        self.assertEqual(lean["roles"], ["redatora"])
        self.assertEqual(lean["code_access"], {"redatora": "scoped-edit"})
        self.assertIn("autoteste", lean["steps"][0]["responsibility"])
        self.assertIn("evidências", lean["steps"][0]["responsibility"])

    def test_unsuitable_tasks_keep_the_standard_plan(self):
        cases = [
            {"accept": []},
            {"accept": [" "]},
            {"scope": []},
            {"scope": ["a.py", "b.py", "c.py"]},
            {"scope": ["billing.py"]},
            {"task": "Revisar a ortografia no README"},
            {"task": "Corrigir a interface", "risk": "low"},
            {"task": "Corrigir permissões", "risk": "low"},
            {"task": "Ajustar cálculo de frete"},
            {"accept": ["Executar testes independentes"]},
            {"accept": ["Solicitar revisão independente"]},
            {"accept": ["Validação independente"]},
        ]
        for options in cases:
            with self.subTest(options=options):
                lean = self.plan(**options)
                self.assertFalse(lean.pop("lean")["applied"])
                self.assertEqual(lean, self.plan(**options, lean=False))

    def test_required_profiles_and_rigorous_mode_are_preserved(self):
        self.project["required"] = ["revisora", "verificadora"]
        lean = self.plan()
        self.assertFalse(lean.pop("lean")["applied"])
        self.assertEqual(lean, self.plan(lean=False))
        self.project["required"] = ["verificadora"]
        lean = self.plan()
        self.assertTrue(lean["lean"]["applied"])
        self.assertEqual(lean["roles"], ["redatora", "verificadora"])
        self.project["mode"] = "rigorous"
        lean = self.plan()
        self.assertFalse(lean.pop("lean")["applied"])
        self.assertEqual(lean, self.plan(lean=False))

    def test_saved_run_recomputes_the_same_plan(self):
        with TemporaryDirectory() as folder:
            repo = Path(folder).resolve()
            request = {
                "task": self.task,
                "accept": self.accept,
                "risk": "auto",
                "scope": self.scope,
                "parallel": 1,
                "limit": 4000,
                "lean": True,
            }
            state = orchestration.start(repo, self.project, request)
            reloaded = json.loads(json.dumps(state))
            plan, layout = orchestration.restore(self.project, reloaded)
            self.assertEqual(plan, self.plan())
            self.assertEqual(list(layout), ["s1"])
            del reloaded["request"]["lean"]
            with self.assertRaisesRegex(ValueError, "Mudaram"):
                orchestration.restore(self.project, reloaded)

    def test_public_plan_and_run_start_agree(self):
        from bugnaldo.cli import main

        with TemporaryDirectory() as folder:
            lab = Path(folder).resolve()
            source = Path(__file__).resolve().parents[1] / "examples" / "store"
            repo = shutil.copytree(source, lab / "repo")
            team_file, state_file = lab / "team.json", lab / "run.json"
            home = lab / "codex"
            home.mkdir()

            def call(*args):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    exit_code = main(
                        [*map(str, args), "--repo", str(repo), "--codex-home", str(home), "--json"]
                    )
                data = json.loads(output.getvalue())
                self.assertEqual(exit_code, 0, data)
                return data

            call("init", "--out", team_file)
            task = (
                "--team",
                team_file,
                "--task",
                self.task,
                "--accept",
                self.accept[0],
                "--scope",
                self.scope[0],
                "--lean",
            )
            output = call("plan", *task)
            start = call("run", "start", "--state", state_file, *task)
            status = call("run", "status", "--team", team_file, "--state", state_file)
            self.assertTrue(output["lean"]["applied"])
            self.assertEqual(output["lean"], start["lean"])
            self.assertEqual(start, status)
            self.assertEqual(len(status["steps"]), 1)
