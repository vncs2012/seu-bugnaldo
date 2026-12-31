"""Uma chamada ao Python para várias reservas e relatos em checkouts independentes."""

import contextlib
import io
import json
import shutil
from unittest.mock import patch

from bugnaldo.cli import main
from tests.test_batch import BatchFixture


class CoordinateTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.other = shutil.copytree(self.repo, self.lab / "outro")
        self.team2 = self.lab / "team2.json"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["init", "--repo", str(self.other), "--out", str(self.team2), "--json"]), 0)
        self.state1, self.state2 = self.lab / "um.json", self.lab / "dois.json"
        self.a = ["--repo", str(self.repo), "--team", str(self.team), "--state", str(self.state1)]
        self.b = ["--repo", str(self.other), "--team", str(self.team2), "--state", str(self.state2)]

    def group(self, operations, *flags, code=0):
        return self.raw(json.dumps({"operations": operations}), *flags, code=code)

    def raw(self, raw, *flags, code=0):
        stream = io.StringIO()
        with patch("sys.stdin", io.StringIO(raw)), contextlib.redirect_stdout(stream):
            rc = main(["coordinate", "--json", *flags])
        self.assertEqual(rc, code, stream.getvalue())
        return json.loads(stream.getvalue())

    def start(self, paths):
        return [
            "orchestrate",
            *paths,
            "--task",
            "Corrigir saldo",
            "--accept",
            "Saldo positivo",
            "--scope",
            "a.py",
            "--mode",
            "auto",
            "--reserve",
            "--brief",
            "--allow-edit",
        ]

    def report(self, paths, result):
        return [
            "advance",
            *paths,
            "--ticket",
            result["reservation"]["ticket"],
            "--instance",
            "dev",
            "--outcome",
            "passed",
            "--summary",
            "Saldo conferido",
            "--evidence",
            "Dois casos",
            "--reserve",
            "--brief",
        ]

    def test_group_delegates_and_advances_without_extra_status(self):
        started = self.group([self.start(self.a), self.start(self.b)], "--allow-edit")
        self.assertEqual(started["failed"], [])
        x, y = started["results"]
        self.assertNotEqual(x["reservation"]["ticket"], y["reservation"]["ticket"])
        for result in (x, y):
            self.assertEqual(result["decision"]["action"], "delegate")
            self.assertNotIn("message", result["next"])
            self.assertEqual(result["reservation"]["packet"]["role"], "dev")
        next_wave = self.group([self.report(self.a, x), self.report(self.b, y)])
        for result in next_wave["results"]:
            self.assertEqual(result["recorded"], "s1")
            self.assertEqual(result["reservation"]["packet"]["role"], "tester")
            self.assertFalse(result["next"]["verified"])
            self.assertNotIn("Dois casos", json.dumps(result))

    def test_invalid_or_unauthorized_input_cannot_start_first_operation(self):
        for bad in (
            ["team", "apply"],
            ["coordinate"],
            ["run", "codex"],
            ["advance", "--repo", "x"],
            ["orchestrate", "--repo", "x", "--help"],
            self.start(self.a),
            self.start(self.b[:-1] + [str(self.state1)]),
            self.start(self.b) + ["--unknown"],
            self.start(self.b[2:]),
            self.start(self.b[:-1] + [str(self.repo / "outra.json")]),
        ):
            with self.subTest(bad=bad):
                self.group([self.start(self.a), bad], "--allow-edit", code=2)
                self.assertFalse(self.state1.exists())
        self.group([self.start(self.a)], code=2)
        self.assertFalse(self.state1.exists())
        for data in ("[]", '{"operations":[]}', '{"operations":[],"operations":[]}', '{"operations":[1]}'):
            self.raw(data, code=2)

    def test_explicit_review_test_requires_separate_permission(self):
        first = self.group([self.start(self.a)], "--allow-edit")["results"][0]
        report = self.report(self.a, first) + ["--tester-plan", "--review-test", '["python3","-V"]']
        before = self.state1.read_bytes()
        with patch("bugnaldo.test_probe.probe") as probe:
            self.group([report], code=2)
            probe.assert_not_called()
        self.assertEqual(self.state1.read_bytes(), before)
        review = self.group([report], "--allow-tests")["results"][0]
        self.assertIn("checks", review["reservation"]["packet"]["context"])

    def test_partial_results_keep_good_reservations_and_recorded_reports(self):
        self.state1.write_text("{}")
        data = self.group([self.start(self.a), self.start(self.b)], "--allow-edit", code=1)
        self.assertEqual(data["failed"], [0])
        self.assertIn("error", data["results"][0])
        first = data["results"][1]
        report = self.report(self.b, first) + ["--file", "fora.py"]
        saved = self.group([report], code=1)["results"][0]
        self.assertEqual(saved["recorded"], "s1")
        self.assertIn("reservation_error", saved)
        self.assertIsNone(saved["reservation"])
        self.assertEqual(json.loads(self.state2.read_text())["steps"]["s1"]["status"], "passed")
