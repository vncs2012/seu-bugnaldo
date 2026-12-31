"""A fila inclui apenas pacotes diretos completos quando o cliente pede."""

import contextlib
import io
import json
from copy import deepcopy
from unittest.mock import patch

from bugnaldo import agenda
from bugnaldo.cli import main
from tests.test_batch import BatchFixture


def direct(body="ação", *, role="dev", action="direct"):
    packet = {
        "agent": "private-agent",
        "id": "s1",
        "revision": "a" * 64,
        "role": role,
        "responsibility": "autoteste",
        "code_access": "scoped-edit" if role == "dev" else "read-only",
        "scope": ["a.py"],
        "context": {
            "objective": body,
            "acceptance": ["X", "Y"],
            "instructions": ["Não arredonde"],
            "files": [{"path": "a.py", "content": body}],
            "sources": [{"text": "origem"}],
        },
    }
    return {"decision": {"action": action}, "reservation": {"ticket": "keep-private", "packet": packet}}


class InlineDirectTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.box = self.lab / "pacotes"
        self.state = self.lab / "state"

    def group(self, *options, code=0, include_box=True, file="a.py"):
        task = [
            "orchestrate",
            "--repo",
            str(self.repo),
            "--state",
            str(self.state),
            "--team",
            str(self.team),
            "--mode",
            "auto",
            "--risk",
            "low",
            "--task",
            "Ajustar exibição",
            "--scope",
            "a.py",
            "--accept",
            "Preservar ç",
            "--reserve",
            "--brief",
            "--allow-edit",
            "--direct",
            "--file",
            file,
        ]
        args = ["coordinate", "--json", "--allow-edit", *options]
        if include_box:
            args.extend(["--outbox", str(self.box)])
        buf = io.StringIO()
        with (
            patch("sys.stdin", io.StringIO(json.dumps({"operations": [task]}))),
            contextlib.redirect_stdout(buf),
        ):
            self.assertEqual(main(args), code, buf.getvalue())
        return json.loads(buf.getvalue())

    def test_inline_matches_saved_direct_view_without_private_credentials(self):
        data = self.group("--inline-direct", "--selective")
        receipt = json.loads((self.box / "0.json").read_text())
        entry = receipt["reservation"]
        self.assertEqual(data["direct"], [0])
        self.assertFalse(data["verified"])
        self.assertEqual(
            data["direct_packets"]["0"], json.loads((self.box / entry["direct_file"]).read_text())
        )
        self.assertNotIn(entry["ticket"], str(data))
        context = data["direct_packets"]["0"]["context"]
        self.assertEqual(context["files"][0]["content"], (self.repo / "a.py").read_text())
        self.assertEqual(context["acceptance"], ["Preservar ç"])
        self.assertEqual(json.loads(self.state.read_text())["steps"]["s1"]["ticket"], entry["ticket"])

    def test_selective_alone_never_prints_a_packet(self):
        out = self.group("--selective")
        self.assertNotIn("direct_packets", out)
        self.assertNotIn("a.py", str(out))
        self.assertTrue((self.box / "0.direct.json").is_file())

    def test_reject_incomplete_consent_before_writes(self):
        self.group("--inline-direct", code=2)
        self.group("--inline-direct", "--selective", code=2, include_box=False)
        self.assertFalse(self.state.exists())
        self.assertFalse(self.box.exists())

    def test_output_error_does_not_serialize_or_repeat(self):
        data = self.group("--inline-direct", "--selective", file="b.py", code=1)
        self.assertEqual(data["failed"], [0])
        self.assertEqual(data["direct"], [])
        self.assertNotIn("direct_packets", data)
        self.assertNotIn("Preservar", str(data))

    def test_mix_resumed_failed_and_direct_keeps_input_indices_and_review(self):
        results = [
            direct("private-a", role="qa", action="delegate"),
            direct("private-b"),
            direct("private-c", role="tester", action="delegate"),
            direct(),
            {"decision": {"action": "review"}},
        ]
        results[0]["reservation"]["resume_instance"] = "private-prior"
        before = deepcopy(results)
        q = agenda.build(results, 1, [1], selective=True, inline_direct=True)
        self.assertEqual(q["start"], [0])
        self.assertEqual(q["queue"], [2])
        self.assertEqual(q["review"], [4])
        self.assertEqual(q["failed"], [1])
        self.assertEqual(q["direct"], [3])
        self.assertEqual(q["direct_packets"], {"3": agenda.direct_view(results[3]["reservation"]["packet"])})
        self.assertNotIn("private", str(q))
        self.assertEqual(before, results)

    def test_bound_is_aggregate_utf8_bytes_never_partial_packets(self):
        jobs = [direct("é" * 4000), direct("ç" * 1000), direct("🚀" * 600), direct("último")]
        q = agenda.build(jobs, 0, [], selective=True, inline_direct=True)
        self.assertEqual(q["direct"], list(range(4)))
        self.assertEqual(list(q["direct_packets"]), ["1", "3"])
        for key, view in q["direct_packets"].items():
            self.assertEqual(view, agenda.direct_view(jobs[int(key)]["reservation"]["packet"]))
        raw = json.dumps(q["direct_packets"], ensure_ascii=False, separators=(",", ":")).encode()
        self.assertLessEqual(len(raw), 8192)
        with patch.object(agenda, "DIRECT_BYTES", len(raw)):
            self.assertEqual(agenda._direct_packets(jobs, [1, 3]), q["direct_packets"])
        with patch.object(agenda, "DIRECT_BYTES", len(raw) - 1):
            self.assertEqual(list(agenda._direct_packets(jobs, [1, 3])), ["1"])

    def test_small_limit_uses_complete_file_without_retry(self):
        with patch.object(agenda, "DIRECT_BYTES", 16):
            data = self.group("--inline-direct", "--selective")
        self.assertEqual(data["direct_packets"], {})
        self.assertEqual(data["direct"], [0])
        self.assertEqual(
            json.loads((self.box / "0.direct.json").read_text())["context"]["acceptance"], ["Preservar ç"]
        )
        self.assertTrue((self.box / "0.packet.json").is_file())
