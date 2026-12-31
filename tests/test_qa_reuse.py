"""O QA pode continuar no cliente sob a mesma identidade e com dois relatos."""

import contextlib
import io
import json
import os
import shutil
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bugnaldo import orchestration as flow, planning, qa_reuse, usage
from bugnaldo.cli import main
from bugnaldo.revision import digest, snapshot
from tests.test_planning import team

MODEL = "codex-model"
INSTANCE = "78d504d2-72b3-4f1b-81d6-6eabd08b6f7d"
ROOT = Path(__file__).resolve().parents[1]


class QAReuseTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(TemporaryDirectory()))
        self.code = self.repo / "view.py"
        self.code.write_text("original")
        self.team = team()

    def start(self, *, mode="balanced", risk="normal", reuse=True, origin="generated"):
        for profile in self.team["roles"]:
            profile["origin"] = origin
        request = {
            "task": "Corrigir a interface da loja",
            "accept": ["Total com frete"],
            "risk": risk,
            "scope": [self.code.name],
            "parallel": 2,
            "limit": 4000,
        }
        if mode:
            request["mode"] = mode
        if reuse:
            request["reuse_qa"] = True
        self.state = flow.start(self.repo, self.team, request)
        self.plan, self.layout = flow.restore(self.team, self.state)

    def reserve(self, key, *, channel="client-brief"):
        step = self.layout[key]
        return flow.reserve(
            self.repo,
            self.team,
            self.state,
            self.plan,
            self.layout,
            self.current(),
            step=key,
            agent=step["role"] if channel == "client-profile" else None,
            brief=channel == "client-brief",
            codex=channel == "codex-exec",
            allow_edit=True,
        )

    def current(self):
        return snapshot(self.repo, self.state["request"]["scope"])

    def report(self, claim, instance, *, model=MODEL, outcome="passed", **options):
        result = {"outcome": outcome, "summary": "Relato útil", "evidence": ["Conferir frete"]}
        return flow.report(
            self.state,
            self.layout,
            self.current(),
            ticket=claim["ticket"],
            instance=instance,
            result=result,
            actual_model=model,
            internal=claim["channel"] == "codex-exec",
            **options,
        )

    def ready_validation(self, *, channel="client-brief", model=MODEL):
        prep = self.reserve("s1", channel=channel)
        self.report(prep, INSTANCE, model=model)
        dev = self.reserve("s2", channel=channel)
        self.code.write_text("candidato")
        with self.assertRaisesRegex(ValueError, "independente"):
            self.report(dev, INSTANCE)
        self.report(dev, "implementador")
        return prep

    def test_opt_in_preserves_checklist_separate_ticket_candidate_revision_and_tester(self):
        for mode, channel, origin in (
            ("auto", "client-brief", "generated"),
            ("balanced", "client-profile", "existing"),
        ):
            with self.subTest(channel=channel):
                self.start(mode=mode, origin=origin)
                self.assertTrue(self.state["request"]["reuse_qa"])
                prep = self.ready_validation(channel=channel)
                tester = self.reserve("s3", channel=channel)
                with self.assertRaisesRegex(ValueError, "independente"):
                    self.report(tester, INSTANCE)
                self.report(tester, "testadora")
                valid = self.reserve("s4", channel=channel)
                self.assertEqual(valid["resume_instance"], INSTANCE)
                self.assertNotIn(INSTANCE, json.dumps(valid["packet"]))
                self.assertNotEqual(valid["ticket"], prep["ticket"])
                self.assertNotEqual(valid["packet"]["revision"], prep["packet"]["revision"])
                self.assertEqual(valid["packet"]["revision"], self.current()["revision"])
                self.assertEqual(valid["packet"]["code_access"], "read-only")
                self.assertEqual(valid["packet"]["context"]["checklist"], ["Conferir frete"])
                flow.restore(self.team, self.state)
                self.assertEqual(self.report(valid, INSTANCE), "s4")
                self.assertEqual(self.state["steps"]["s4"]["instance"], self.state["steps"]["s1"]["instance"])
                flow.restore(self.team, self.state)
                self.code.write_text("original")

    def test_adaptive_mode_is_required_and_classic_contract_matches_previous_plan(self):
        with self.assertRaisesRegex(ValueError, "--mode"):
            self.start(mode=None)
        for mode in (None, "balanced"):
            self.start(mode=mode, reuse=False)
            request = self.state["request"]
            self.assertNotIn("reuse_qa", request)
            old_plan = planning.plan(
                self.team,
                request["task"],
                request["accept"],
                request["risk"],
                mode=mode,
                scope=request["scope"],
            )
            self.assertEqual(digest([self.team, request, old_plan]), self.state["contract"])

    def test_high_risk_rigorous_and_missing_opt_in_keep_distinct_roles_and_instances(self):
        for controls in ({"risk": "high"}, {"mode": "rigorous"}, {"reuse": False}):
            with self.subTest(controls=controls):
                self.start(**controls)
                self.ready_validation()
                valid = self.reserve("s4")
                self.assertNotIn("resume_instance", valid)
                with self.assertRaisesRegex(ValueError, "independente"):
                    self.report(valid, INSTANCE)
                self.report(valid, "validadora")
                self.code.write_text("original")

    def test_switching_client_channel_or_using_codex_exec_disallows_reuse(self):
        self.start()
        self.ready_validation()
        for channel in ("client-profile", "codex-exec"):
            with self.subTest(channel=channel):
                prior = deepcopy(self.state)
                valid = self.reserve("s4", channel=channel)
                self.assertNotIn("resume_instance", valid)
                with self.assertRaisesRegex(ValueError, "independente"):
                    self.report(valid, INSTANCE)
                self.state = prior
        self.start()
        self.ready_validation(channel="codex-exec")
        self.assertNotIn("resume_instance", self.reserve("s4", channel="codex-exec"))

    def test_compatible_actual_model_required_and_fallback_new_instance_can_differ(self):
        self.start()
        self.ready_validation()
        valid = self.reserve("s4")
        self.assertEqual(valid["resume_instance"], INSTANCE)
        for model in (None, "other-model"):
            with self.subTest(model=model), self.assertRaisesRegex(ValueError, "modelo"):
                self.report(valid, INSTANCE, model=model)
        self.report(valid, "novo-qa", model="other-model")
        self.assertNotIn("resume_instance", self.state["steps"]["s4"])
        flow.restore(self.team, self.state)
        self.start()
        self.ready_validation(model=None)
        self.assertNotIn("resume_instance", self.reserve("s4"))

    def test_requested_model_must_match_confirmed_preparation_model(self):
        self.start()
        self.ready_validation()
        validation = {"channel": "client-brief", "metrics": {"model": "other-model"}}
        self.assertIsNone(qa_reuse.compatible_preparation(self.state, self.layout, "s4", validation))
        validation["metrics"]["model"] = MODEL
        self.assertIsNotNone(qa_reuse.compatible_preparation(self.state, self.layout, "s4", validation))

    def test_changed_candidate_revision_rejects_a_reused_report(self):
        self.start()
        self.ready_validation()
        valid = self.reserve("s4")
        self.code.write_text("candidato alterado sem reserva")
        with self.assertRaisesRegex(ValueError, "independente"):
            self.report(valid, INSTANCE)

    def test_retry_revokes_any_open_offer_and_allows_distinct_instance(self):
        self.start()
        self.ready_validation()
        tester = self.reserve("s3")
        valid = self.reserve("s4")
        self.assertIn("resume_instance", valid)
        self.report(tester, "testadora", outcome="failed")
        flow.retry(self.state, "s3", False)
        flow.restore(self.team, self.state)
        with self.assertRaisesRegex(ValueError, "independente"):
            self.report(valid, INSTANCE)
        self.report(valid, "nova-qa")

    def test_later_parallel_retry_preserves_already_completed_qa_reuse(self):
        self.start()
        self.ready_validation()
        tester = self.reserve("s3")
        self.report(self.reserve("s4"), INSTANCE)
        self.report(tester, "testadora", outcome="blocked")
        flow.retry(self.state, "s3", False)
        flow.restore(self.team, self.state)
        self.report(self.reserve("s3"), "nova-testadora")
        flow.restore(self.team, self.state)

    def test_retry_of_failed_reuse_preserves_history_and_rejects_old_instance(self):
        self.start()
        self.ready_validation()
        valid = self.reserve("s4")
        self.report(valid, INSTANCE, outcome="failed")
        flow.retry(self.state, "s4", False)
        flow.restore(self.team, self.state)
        self.assertEqual(self.state["history"][0]["instance"], INSTANCE)
        new = self.reserve("s4")
        self.assertNotIn("resume_instance", new)
        with self.assertRaisesRegex(ValueError, "independente"):
            self.report(new, INSTANCE)
        self.report(new, "nova-qa")
        flow.restore(self.team, self.state)

    def test_restore_rejects_unauthorized_duplicates_in_active_and_historical_rows(self):
        self.start()
        self.ready_validation()
        valid = self.reserve("s4")
        self.report(valid, INSTANCE, outcome="failed")
        saved = self.state
        for tamper in (
            lambda state: state["steps"]["s4"].pop("resume_instance"),
            lambda state: state["steps"]["s4"]["metrics"].update(actual_model="other-model"),
            lambda state: state["steps"]["s4"].update(channel="client-profile"),
            lambda state: state["steps"]["s4"].update(revision="other-revision"),
        ):
            with self.subTest(tamper=tamper):
                forged = deepcopy(saved)
                tamper(forged)
                with self.assertRaises(ValueError):
                    flow.restore(self.team, forged)
        flow.retry(self.state, "s4", False)
        self.state["history"][0].pop("resume_instance")
        with self.assertRaisesRegex(ValueError, "repetida"):
            flow.restore(self.team, self.state)

    def test_session_delta_rejects_decreasing_totals_and_inconsistent_counter_sets(self):
        baseline = {"input_tokens": 100, "cached_input_tokens": 10, "output_tokens": 9}
        preparation = {"metrics": {"usage_source": "session", "usage": baseline}}
        for totals in (
            dict(baseline),
            dict(baseline, input_tokens=99),
            dict(baseline, cached_input_tokens=11),
            {"input_tokens": 110, "output_tokens": 12},
        ):
            with self.subTest(totals=totals), self.assertRaisesRegex(ValueError, "contadores"):
                qa_reuse.delta(preparation, totals)

    def test_restore_validates_opt_in_against_the_saved_contract(self):
        self.start()
        self.state["request"].pop("reuse_qa")
        with self.assertRaisesRegex(ValueError, "pedido"):
            flow.restore(self.team, self.state)


class QAReuseCLITests(unittest.TestCase):
    def setUp(self):
        self.lab = Path(self.enterContext(TemporaryDirectory()))
        self.repo = shutil.copytree(ROOT / "examples/store", self.lab / "repo")
        self.code = self.repo / "loja.py"
        self.code.write_text("antes")
        home = self.lab / "home"
        codex = home / ".codex"
        codex.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {"HOME": str(home), "CODEX_HOME": str(codex)}))
        self.team = self.lab / "team.json"
        self.state = self.lab / "run.json"
        self.log = self.lab / "qa.jsonl"
        self.call("init", "--out", self.team)
        self.options = ("--team", self.team, "--state", self.state)

    def call(self, *args, expected=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            code = main([*map(str, args), "--repo", str(self.repo), "--json"])
        result = json.loads(stream.getvalue())
        self.assertEqual(code, expected, result)
        return result

    def start(self, *args, command=("run", "start"), expected=0):
        return self.call(
            *command,
            *self.options,
            "--task",
            "Corrigir interface da loja",
            "--accept",
            "Conferir total com frete",
            "--scope",
            self.code.name,
            *args,
            expected=expected,
        )

    def dispatch(self, *args):
        return self.call("run", "dispatch", *self.options, "--brief", *args)

    def report(self, claim, instance, *args, command=("run", "report"), expected=0):
        return self.call(
            *command,
            *self.options,
            "--ticket",
            claim["ticket"],
            "--instance",
            instance,
            "--model",
            MODEL,
            "--outcome",
            "passed",
            "--summary",
            "Conferido",
            "--evidence",
            "Total com frete correto",
            *args,
            expected=expected,
        )

    def write_session(self, *counts):
        rows = [{"type": "session_meta", "payload": {"id": INSTANCE}}]
        rows.extend(
            {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": count}}}
            for count in counts
        )
        self.log.write_text("".join(json.dumps(row) + "\n" for row in rows))

    def check_candidate(self):
        author = self.dispatch("--allow-edit")
        self.code.write_text("depois")
        self.report(author, "autor")
        self.report(self.dispatch(), "tester")
        return self.dispatch()

    def test_archives_only_the_increment_from_two_exports_on_the_same_session(self):
        self.start("--reuse-qa", expected=2)
        self.start("--reuse-qa", command=("orchestrate",), expected=2)
        initial = self.start("--reuse-qa", "--mode", "auto", "--reserve", "--brief", command=("orchestrate",))
        self.assertTrue(json.loads(self.state.read_text())["request"]["reuse_qa"])
        before = {"input_tokens": 50, "cached_input_tokens": 10, "output_tokens": 3}
        after = {"input_tokens": 110, "cached_input_tokens": 40, "output_tokens": 7}
        self.write_session(before)
        self.report(initial["reservation"], INSTANCE, "--usage-session", self.log)
        validator = self.check_candidate()
        self.assertEqual(validator["resume_instance"], INSTANCE)
        self.write_session(before, after)
        result = self.report(validator, INSTANCE, "--usage-session", self.log, command=("advance",))
        self.assertEqual(result["measurement"]["total_tokens"], 64)
        state = json.loads(self.state.read_text())
        self.assertEqual(state["steps"]["s1"]["metrics"]["usage"], before)
        self.assertEqual(
            state["steps"]["s4"]["metrics"]["usage"],
            {"input_tokens": 60, "cached_input_tokens": 30, "output_tokens": 4},
        )
        self.assertEqual(usage.summary(state, self.repo)["observed_tokens"], 117)
        self.assertEqual(self.call("run", "status", *self.options)["status"], "reported")

    def test_reused_session_usage_requires_a_prior_export_and_can_use_per_attempt_counts(self):
        self.start("--reuse-qa", "--mode", "balanced")
        self.report(self.dispatch(), INSTANCE)
        validator = self.check_candidate()
        self.write_session({"input_tokens": 110, "output_tokens": 7})
        before = self.state.read_bytes()
        self.report(validator, INSTANCE, "--usage-session", self.log, expected=2)
        self.assertEqual(self.state.read_bytes(), before)
        counts = self.lab / "counts.json"
        counts.write_text('{"input_tokens":5,"output_tokens":1}')
        self.assertEqual(self.report(validator, INSTANCE, "--usage-file", counts)["status"], "reported")
