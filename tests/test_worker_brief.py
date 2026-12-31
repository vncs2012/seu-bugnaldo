import contextlib
import io
import json
import stat
import unittest
from copy import deepcopy
from unittest.mock import patch

from bugnaldo import reports
from bugnaldo.cli import main
from bugnaldo.worker_brief import project
from tests import test_preflight
from tests.test_batch import PASSED, BatchFixture


class BriefTests(unittest.TestCase):
    def setUp(self):
        review = {
            "diff_check": "passed", "depth": "deep", "coverage_complete": True, "scope_gaps": 0, "review_paths": ["m.py"],
            "recommendations": ["reuse_passed_comparison_without_rerunning_checks"],
            "signal": {"depth": "deep", "reuse": True, "reasons": [], "action": "review"},
            "complexity": {"unknown_files": 0, "changed_files": 1},
            "checks_reusable": True, "rerun_checks": False,
        }

        def side(status, failures):
            return {
                "status": status, "commands": [{"status": status, "exit_code": failures}],
                "counts": {"passed": 3 - failures, "failed": failures, "total": 3, "skipped": 0},
            }

        context = {
            "role": "tester", "code_access": "read-only", "review": review, "rules": ["validar"],
            "tools": ["browser"], "skills": ["custom"], "sources": [{"text": "nota"}],
            "acceptance": ["limite"], "instructions": ["Não alterar banco."], "reads": 1,
            "checks": {"status": "passed", "base": side("failed", 1), "candidate": side("passed", 0),
                       "differences": {"status": "fixed", "commands": ["fixed"],
                                       "counts": {"total": 0, "passed": 1, "failed": -1, "skipped": 0}}},
        }
        self.packet = {"role": "tester", "code_access": "read-only", "context": context,
                       "scope": ["m.py"], "responsibility": "testes", "revision": "abc"}

    def test_brief_keeps_review_depth_and_instructions(self):
        before = deepcopy(self.packet)
        small = project(self.packet)
        self.assertEqual(self.packet, before)
        self.assertLess(len(json.dumps(small)), len(json.dumps(before)))
        for name in ("role", "scope", "revision", "code_access", "responsibility"):
            self.assertEqual(small[name], before[name])
        for name in ("rules", "acceptance", "instructions", "tools", "skills", "sources"):
            self.assertEqual(small["context"][name], before["context"][name])
        proof = small["context"]["review"]
        self.assertEqual(proof["depth"], "deep")
        self.assertEqual((proof["base_failed"], proof["candidate_passed"], proof["skipped"]), (1, 3, 0))
        self.assertNotIn("checks", small["context"])

    def test_valid_proof_pins_reuse_and_preserves_independent_review(self):
        view = project(self.packet)
        self.assertIs(view["context"]["review"]["rerun_checks"], False)
        self.assertEqual(view["context"]["review"]["checked_commands"], 1)
        self.assertIn("Revise o diff", view["validation"])
        self.assertIn("Não liste", view["navigation"])
        for key, invalid in (("code_access", "scoped-edit"), ("revision", ""), ("scope", []), ("role", "dev")):
            with self.subTest(key=key):
                untrusted = project(dict(self.packet, **{key: invalid}))
                self.assertNotIn("validation", untrusted)
                self.assertIn("checks", untrusted["context"])

    def test_unchanged_and_mixed_results(self):
        for mixed in (False, True):
            pkt = deepcopy(self.packet)
            c = pkt["context"]["checks"]
            if mixed:
                c["base"]["commands"].extend(deepcopy(c["candidate"]["commands"]))
                c["candidate"]["commands"] *= 2
                c["differences"]["commands"].append("unchanged")
            else:
                c["base"] = deepcopy(c["candidate"])
                c["differences"] = {"status": "unchanged", "commands": ["unchanged"],
                                    "counts": dict.fromkeys(c["candidate"]["counts"], 0)}
            view = project(pkt)
            self.assertIn("validation", view)
            self.assertEqual(view["context"]["review"]["fixed_commands"], int(mixed))
            self.assertEqual(view["context"]["review"]["checked_commands"], 1 + int(mixed))

    def test_no_policy_on_missing_diff_or_skips(self):
        del self.packet["context"]["review"]["diff_check"]
        self.assertNotIn("validation", project(self.packet))
        self.assertIn("checks", project(self.packet)["context"])

    def test_do_not_hide_partial_or_failed_checks(self):
        for path, value in [
            ("review.diff_check", "failed"), ("review.rerun_checks", True),
            ("checks.differences.counts.total", False), ("functional", {"status": "covered", "passed": 0}),
            ("review.signal.reuse", False), ("review.signal.action", "investigate"),
            ("review.scope_gaps", 1), ("review.complexity.unknown_files", 1),
            ("review.review_paths", ["outro.py"]), ("checks.candidate.counts.skipped", 1),
            ("checks.candidate.counts.total", 1), ("checks.status", "error"),
            ("checks.candidate.commands", []), ("checks.base.commands", []),
            ("checks.differences.commands", ["inconclusive"]), ("functional", {"status": "failed"}),
            ("review.error", "indisponível"), ("checks.base", None), ("checks.new", "extra"),
        ]:
            with self.subTest(key=path):
                packet = deepcopy(self.packet)
                ctx = packet["context"]
                parent = ctx
                *fields, name = path.split(".")
                for field in fields:
                    parent = parent[field]
                parent[name] = value
                projected = project(packet)
                self.assertNotIn("validation", projected)
                out = projected["context"]
                for field in ("checks", "review"):
                    self.assertEqual(out[field], ctx[field])

    def test_context_selection_is_explicit_and_requires_a_boolean(self):
        item = dict(repo="r", outbox="o", index=0, state="s", team="t", instance="dev", result=PASSED)
        with patch.object(reports, "_ticket", return_value="receipt"):
            self.assertNotIn("--auto-context", reports.operation(item))
            self.assertIn("--auto-context", reports.operation(dict(item, auto_context=True)))
            with self.assertRaises(ValueError):
                reports.operation(dict(item, auto_context="false"))


class BriefCommandTests(BatchFixture):
    job = test_preflight.PreflightTests.job

    def launch(self, *, prepare=True, direct=False, briefs=True):
        self.state = self.lab / "state"
        self.box = self.lab / "box"
        args = ["coordinate", "--json", "--outbox", str(self.box), "--allow-edit"]
        if prepare:
            args.append("--prepare")
        if briefs is not None:
            args.append("--worker-briefs" if briefs else "--no-worker-briefs")
        body = json.dumps({"operations": [self.job(direct=direct)]})
        with patch("sys.stdin", io.StringIO(body)), contextlib.redirect_stdout(io.StringIO()) as output:
            rc = main(args)
        self.assertNotIn("ticket", output.getvalue())
        return rc

    def test_outbox_does_not_replace_receipt_or_full_packet(self):
        self.assertEqual(self.launch(), 0)
        short = self.box / "0.worker.json"
        self.assertEqual(stat.S_IMODE(short.stat().st_mode), 0o600)
        self.assertEqual(json.loads(short.read_text()), project(json.loads((self.box / "0.packet.json").read_text())))
        self.assertIn("ticket", (self.box / "0.json").read_text())
        self.assertNotIn("ticket", short.read_text())

    def test_prepared_default_publishes_only_a_reference_and_preserves_original(self):
        self.assertEqual(self.launch(briefs=None), 0)
        item = json.loads((self.box / "queue.json").read_text())["items"][0]
        self.assertEqual(item["ref"], "0.worker.json")
        self.assertTrue((self.box / item["ref"]).is_file())
        self.assertTrue((self.box / "0.packet.json").is_file())
        self.assertNotIn(str(self.repo), str(item))
        self.assertNotIn("ticket", str(item))

    def test_opt_out_still_uses_original_files(self):
        self.assertEqual(self.launch(briefs=False), 0)
        item = json.loads((self.box / "queue.json").read_text())["items"][0]
        self.assertNotIn("ref", item)
        self.assertNotIn("project", item)
        self.assertTrue((self.box / "0.packet.json").exists())
        self.assertFalse((self.box / "0.worker.json").exists())

    def test_no_extra_copy_of_direct_jobs(self):
        self.assertEqual(self.launch(direct=True), 0)
        self.assertTrue((self.box / "0.direct.json").exists())
        self.assertFalse((self.box / "0.worker.json").exists())

    def test_reject_before_reserving_without_prepare(self):
        self.assertEqual(self.launch(prepare=False), 2)
        self.assertFalse(self.state.exists())
