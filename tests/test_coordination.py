"""Contrato da CLI agrupada, interoperabilidade e limites das reservas."""

import json

from tests.test_batch import BatchFixture


class CoordinationTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.state = self.lab / "exec.json"

    def command(self, op, *args, code=0):
        return self.cli(op, "--team", self.team, "--state", self.state, *args, code=code)

    def start(self, *args, code=0):
        return self.command(
            "orchestrate",
            "--task",
            "Corrigir saldo",
            "--scope",
            "a.py",
            "--accept",
            "Saldo igual a 2",
            *args,
            code=code,
        )

    def complete(self, ticket, name, *args, code=0):
        return self.command(
            "advance",
            "--ticket",
            ticket,
            "--instance",
            name,
            "--outcome",
            "passed",
            "--summary",
            "Resultado independente",
            "--evidence",
            "Conferência local",
            *args,
            code=code,
        )

    def test_combined_and_classic_interoperate(self):
        initial = self.start("--compact")
        self.assertIsNone(initial["reservation"])
        self.assertEqual(initial["next"]["action"], "dispatch")
        reservation = self.cli(
            "run", "dispatch", "--team", self.team, "--state", self.state, "--allow-edit", "--brief"
        )
        (self.repo / "a.py").write_text("saldo = 2\n")
        step = self.complete(reservation["ticket"], "autor", "--reserve", "--brief", "--compact")
        self.assertEqual(step["recorded"], "s1")
        self.assertEqual(step["reservation"]["packet"]["code_access"], "read-only")
        self.assertNotIn("Resultado independente", json.dumps(step))
        done = self.complete(step["reservation"]["ticket"], "tester", "--reserve", "--brief", "--compact")
        self.assertIsNone(done["reservation"])
        self.assertEqual(done["next"]["action"], "review")
        self.assertFalse(done["next"]["verified"])

    def test_delta_and_explicit_scope(self):
        revision = self.git("rev-parse", "HEAD").decode()
        (self.repo / "a.py").write_text("saldo = 42\n")
        result = self.start("--reserve", "--brief", "--allow-edit", "--file", "a.py", "--since", revision)
        packet = result["reservation"]["packet"]
        self.assertIn("saldo = 42", json.dumps(packet["context"]["files"]))
        raw = self.state.read_text()
        self.assertNotIn("saldo = 42", raw)
        from bugnaldo.planning import _bytes

        self.assertEqual(json.loads(raw)["steps"]["s1"]["metrics"]["packet_bytes"], _bytes(packet))

    def test_outside_scope_is_not_reserved(self):
        result = self.start("--reserve", "--brief", "--allow-edit", "--file", "b.py", code=1)
        self.assertIn("escopo", result["reservation_error"])
        self.assertIsNone(result["reservation"])
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s1"]["status"], "pending")

    def test_reuse_only_exact_sources(self):
        args = ("--reserve", "--brief", "--allow-edit")
        reservation = self.start(*args)["reservation"]
        source_id = reservation["sources_id"]
        self.assertTrue(reservation["packet"]["context"]["sources"])
        self.state = self.lab / "resume.json"
        packet = self.start(*args, "--known-sources", source_id)["reservation"]["packet"]
        self.assertEqual(packet["context"]["reuse_sources"], source_id)
        self.assertNotIn("sources", packet["context"])
        self.state = self.lab / "new.json"
        (self.repo / "notas.md").write_text("Regra da nova revisão.")
        fresh = self.start(*args, "--known-sources", source_id)["reservation"]
        self.assertNotEqual(fresh["sources_id"], source_id)
        self.assertIn("Regra da nova", str(fresh["packet"]))

    def test_missing_base_does_not_consume_a_slot_or_discard_report(self):
        first = self.start("--reserve", "--brief", "--allow-edit")["reservation"]
        result = self.complete(
            first["ticket"], "autor", "--reserve", "--brief", "--since", "HEAD", "--file", "a.py", code=1
        )
        self.assertEqual(result["recorded"], "s1")
        self.assertIsNone(result["reservation"])
        self.assertEqual(result["next"]["ready"][0]["id"], "s2")
        saved = json.loads(self.state.read_text())["steps"]
        self.assertEqual(saved["s1"]["status"], "passed")
        self.assertEqual(saved["s2"], {"status": "pending"})

    def test_truncation_is_explicit_and_does_not_lock_task(self):
        (self.repo / "a.py").write_text("x" * 5000)
        result = self.start("--reserve", "--brief", "--allow-edit", "--file", "a.py", code=1)
        self.assertIn("truncada", result["reservation_error"])
        self.assertIsNone(result["reservation"])

    def test_invalid_flags_have_no_side_effects(self):
        for args in [
            ("--reserve",),
            ("--brief",),
            ("--since", "HEAD"),
            ("--allow-edit",),
            ("--file", "a.py"),
        ]:
            with self.subTest(args=args):
                self.start(*args, code=2)
                self.assertFalse(self.state.exists())

    def test_tester_plan_with_real_counts_and_probe(self):
        import sys

        initial = self.start("--reserve", "--brief", "--allow-edit")["reservation"]
        (self.repo / "a.py").write_text("saldo = 2\n")
        counts = self.lab / "counts.json"
        counts.write_text('{"input_tokens":123,"cached_input_tokens":100,"output_tokens":10}')
        cmd = json.dumps(
            [
                sys.executable,
                "-B",
                "-c",
                "import unittest, a\nclass TestSaldo(unittest.TestCase):\n def test_saldo(self): self.assertEqual(a.saldo,2)\nunittest.main()",
            ]
        )
        data = self.complete(
            initial["ticket"],
            "dev",
            "--usage-file",
            counts,
            "--reserve",
            "--brief",
            "--tester-plan",
            "--review-test",
            cmd,
            "--review-test",
            cmd,
            "--compact",
        )
        context = data["reservation"]["packet"]["context"]
        self.assertEqual(data["measurement"]["total_tokens"], 133)
        self.assertEqual(context["checks"]["status"], "passed")
        self.assertTrue(context["review"])
        self.assertNotIn("import a", self.state.read_text())
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s2"]["status"], "running")

    def test_invalid_review_preserves_ticket(self):
        ticket = self.start("--reserve", "--brief", "--allow-edit")["reservation"]["ticket"]
        before = self.state.read_bytes()
        for args in (
            ("--review-test", "[]"),
            ("--tester-plan", "--review-test", "bad"),
            ("--tester-plan", "--review-timeout", "0"),
        ):
            self.complete(ticket, "dev", "--reserve", "--brief", *args, code=2)
            self.assertEqual(before, self.state.read_bytes())

    def test_only_matching_tester_history(self):
        from bugnaldo.tester import guidance

        packet = {"id": "s2", "agent": "auditor"}
        row = dict(agent="auditor", role="tester", model="m", risk="normal", measured_sources=3, p80=42)
        state = {"request": {"policy": {"history": [row]}}, "steps": {"s2": {"metrics": {"model": "m"}}}}
        self.assertEqual(guidance(state, packet, "normal")["p80_tokens"], 42)
        self.assertIsNone(guidance(state, packet, "high"))
        row["measured_sources"] = 2
        self.assertIsNone(guidance(state, packet, "normal"))

    def test_adaptive_flow_decisions_and_legacy_default(self):
        original = self.team.read_bytes()
        preview = self.cli(
            "plan",
            "--team",
            self.team,
            "--task",
            "Corrigir saldo",
            "--scope",
            "a.py",
            "--accept",
            "Saldo igual a 2",
            "--mode",
            "auto",
            "--compact",
        )
        initial = self.start("--mode", "auto", "--reserve", "--brief", "--allow-edit", "--compact")
        self.assertEqual(initial["adaptive"], preview["adaptive"])
        self.assertEqual(initial["decision"]["action"], "delegate")
        self.assertNotIn(initial["reservation"]["ticket"], json.dumps(initial["decision"]))
        (self.repo / "a.py").write_text("saldo = 2\n")
        step = self.complete(initial["reservation"]["ticket"], "autor", "--reserve", "--brief", "--compact")
        self.assertEqual(step["adaptive"], initial["adaptive"])
        packet = step["reservation"]["packet"]
        self.assertEqual(packet["role"], "tester")
        self.assertNotIn("checks", packet["context"])
        self.assertFalse(packet["context"]["review"]["signal"]["reuse"])
        final = self.complete(step["reservation"]["ticket"], "tester", "--compact")
        self.assertEqual(final["decision"]["action"], "review")
        self.assertFalse(final["next"]["verified"])
        self.assertEqual(self.team.read_bytes(), original)
        self.state = self.lab / "legacy.json"
        self.assertNotIn("adaptive", self.start())

    def test_mode_contract_cannot_change_mid_run(self):
        first = self.start("--mode", "balanced", "--reserve", "--brief", "--allow-edit")
        state = json.loads(self.state.read_text())
        state["request"]["mode"] = "auto"
        self.state.write_text(json.dumps(state))
        self.complete(first["reservation"]["ticket"], "dev", code=2)
        self.assertEqual(json.loads(self.state.read_text()), state)

    def test_mode_and_lean_are_exclusive(self):
        self.start("--lean", "--mode", "auto", code=2)
        self.assertFalse(self.state.exists())

    def test_adaptive_tester_reuses_only_valid_comparison(self):
        import sys

        first = self.start("--mode", "balanced", "--reserve", "--brief", "--allow-edit")
        (self.repo / "a.py").write_text("saldo = 2\n")
        command = json.dumps(
            [
                sys.executable,
                "-B",
                "-c",
                "import unittest, a\nclass TestSaldo(unittest.TestCase):\n def test_saldo(self): self.assertEqual(a.saldo,2)\nunittest.main()",
            ]
        )
        step = self.complete(
            first["reservation"]["ticket"],
            "autor",
            "--reserve",
            "--brief",
            "--tester-plan",
            "--review-test",
            command,
            "--compact",
        )
        ctx = step["reservation"]["packet"]["context"]
        self.assertEqual(ctx["checks"]["status"], "passed")
        self.assertTrue(ctx["review"]["signal"]["reuse"])
        self.assertNotIn("import unittest", json.dumps(step["decision"]))
