"""Revisão de alterações com conteúdo de teste inteiramente sintético."""

import contextlib
import io
import json
import unittest
from unittest.mock import patch

from bugnaldo import review


def change(path, before=None, after=None, *, task="t1", before_mode=0o644, after_mode=0o644):
    return {
        "task": task,
        "path": path,
        "before": before,
        "after": after,
        "before_mode": None if before is None else before_mode,
        "after_mode": None if after is None else after_mode,
    }


def findings(report):
    return [(item["task"], item["code"], item["line"]) for item in report["findings"]]


class ReviewTests(unittest.TestCase):
    def test_only_effective_changes_with_deterministic_statistics(self):
        changes = [
            change("unchanged", b"x", b"x"),
            change("outro.py", None, "# olá\n".encode(), task="t2"),
            change("alterado.txt", b"igual\r\nantiga\r\nfim", b"igual\r\nnova\r\noutra\r\nfim"),
            change("removido.txt", b"a\nb"),
            change("script", b"echo x\n", b"echo x\n", after_mode=0o755),
            change("vazio", None, b""),
            change("final.txt", b"linha", b"linha\n"),
        ]
        result = review.analyze(changes)
        self.assertEqual(review.analyze(changes[::-1]), result)
        self.assertEqual(
            [(item["path"], item["kind"], item["added"], item["removed"]) for item in result["files"]],
            [
                ("alterado.txt", "modified", 2, 1),
                ("final.txt", "modified", 1, 1),
                ("removido.txt", "deleted", 0, 2),
                ("script", "mode-only", 0, 0),
                ("vazio", "added", 0, 0),
                ("outro.py", "added", 1, 0),
            ],
        )
        self.assertEqual(findings(result), [("t1", "file-deleted", None), ("t1", "executable-added", None)])
        self.assertFalse(result["blocked"])
        self.assertEqual(result["omitted"], 0)

    def test_new_conflicts_and_both_credential_patterns_never_include_source(self):
        before = b"token=preexisting-synthetic\n> unchanged\n"
        tail = (
            b"<<< not-a-conflict\n<<<<<<< synthetic-branch\n||||||| original\n=======\n"
            b">>>>>>> incoming\nAuthorization: fixture not-a-real-secret\n"
            b"ASIA0123456789ABCDEF\nBearer short-fixture\n"
        )
        result = review.analyze([change("config.txt", before, before + tail)])
        self.assertEqual(
            findings(result),
            [
                ("t1", "conflict-marker", 4),
                ("t1", "conflict-marker", 5),
                ("t1", "conflict-marker", 6),
                ("t1", "conflict-marker", 7),
                ("t1", "possible-credential", 8),
                ("t1", "possible-credential", 9),
                ("t1", "possible-credential", 10),
            ],
        )
        self.assertEqual(result["blocked_tasks"], ["t1"])
        serialized = json.dumps(result)
        for content in (
            "preexisting-synthetic",
            "synthetic-branch",
            "not-a-real-secret",
            "ASIA0123",
            "short-fixture",
            "incoming",
        ):
            self.assertNotIn(content, serialized)

    def test_marker_after_utf8_bom(self):
        result = review.analyze([change("entrada.txt", None, "\ufeff<<<<<<< HEAD\n".encode())])
        self.assertEqual(findings(result), [("t1", "conflict-marker", 1)])

    def test_existing_lines_and_syntax_errors_can_shift_without_new_blockers(self):
        before = b"token=synthetic-old\n<<<<<<< old\nvalid\n"
        after = b"valid\nnew\ntoken=synthetic-old\n<<<<<<< old\n"
        result = review.analyze([change("data.txt", before, after)])
        self.assertFalse(result["blocked"])

        result = review.analyze(
            [
                change("programa.py", b"return\n", "# comentário\nreturn\n".encode()),
            ]
        )
        self.assertFalse(result["blocked"])

    def test_new_python_errors_are_static_and_do_not_print_source(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            result = review.analyze(
                [
                    change("a.py", b"pass\n", b"return\n"),
                    change("b.py", b"return\n", b"def fixture_private_source(\n"),
                    change("c.py", None, b'raise RuntimeError("fixture not executed")\n'),
                    change("d.py", None, b'1 is "fixture appears in a Python warning"\n'),
                    change("e.py", None, b"# coding: fictional-encoding\npass\n"),
                ]
            )
        self.assertEqual(
            findings(result),
            [
                ("t1", "python-syntax", 1),
                ("t1", "python-syntax", 1),
                ("t1", "python-syntax", None),
            ],
        )
        self.assertEqual(stderr.getvalue(), "")
        self.assertNotIn("fixture", json.dumps(result))

    def test_reports_new_test_skip_and_trailing_whitespace(self):
        old = b"def test_result():\n    assert True\n"
        result = review.analyze(
            [
                change("tests/test_result.py", old, b"@pytest.mark.skip\n" + old + b" \n"),
                change("tool.py", b"", b"@skip\ndef ordinary():\n    pass\n"),
                change("run.sh", b"hello\n", b"hello\n", before_mode=0o755),
            ]
        )
        self.assertFalse(result["blocked"])
        self.assertEqual(
            findings(result),
            [
                ("t1", "mode-changed", None),
                ("t1", "test-disabled", 1),
                ("t1", "trailing-whitespace", 4),
            ],
        )

    def test_fails_closed_for_binary_and_analysis_limits(self):
        result = review.analyze(
            [
                change("imagem", "versão anterior".encode(), b"IMG\x00fake", task="binary"),
                change("invalid", None, b"\xff", task="encoding"),
                change("long", None, b"a" * (review._MAX_LINE_CHARS + 1), task="line"),
                change("large", None, b"a" * (review._MAX_FILE_BYTES + 1), task="size"),
                change("many", None, b"\n" * (review._MAX_LINES + 1), task="lines"),
                change("diff", b"a\nb\n" * 600, b"b\na\n" * 600, task="quadratic"),
            ]
        )
        self.assertEqual(
            result["blocked_tasks"], ["binary", "encoding", "line", "lines", "quadratic", "size"]
        )
        self.assertEqual(
            [code for _, code, _ in findings(result)],
            [
                "binary-content",
                "binary-content",
                "analysis-limit",
                "analysis-limit",
                "analysis-limit",
                "analysis-limit",
            ],
        )
        self.assertTrue(all(item["added"] is None and item["removed"] is None for item in result["files"]))

    def test_cumulative_diff_budget_blocks_unreviewed_tasks(self):
        changes = [
            change("one.txt", b"a\nb\n", b"b\na\n"),
            change("two.txt", b"a\nb\n", b"b\na\n", task="t2"),
        ]
        with patch.object(review, "_Budget", return_value=review._Budget(diff_work=4)):
            result = review.analyze(changes)
        self.assertEqual(result["blocked_tasks"], ["t2"])
        self.assertEqual(findings(result), [("t2", "analysis-limit", None)])

    def test_reports_blocked_tasks_even_when_findings_are_omitted(self):
        tokens = b"".join(f"token=synthetic-fixture-{i}\n".encode() for i in range(110))
        result = review.analyze(
            [
                change("a-warning.txt", None, b"new \n"),
                change("b-many.txt", None, tokens, task="t2"),
                change("c-last.txt", None, b"token=last-synthetic-fixture\n", task="t3"),
            ]
        )
        self.assertTrue(result["blocked"])
        self.assertEqual(result["blocked_tasks"], ["t2", "t3"])
        self.assertEqual(len(result["findings"]), review._MAX_FINDINGS)
        self.assertEqual(result["omitted"], 12)
        self.assertTrue(all(item["task"] == "t2" for item in result["findings"]))

    def test_invalid_metadata_does_not_echo_the_input(self):
        good = change("ok", None, b"")
        for changes in [
            [good, good],
            [change("token=synthetic-fixture", None, b"")],
            [change("../outside", None, b"")],
            [change("file", None, b"", task="glpat-synthetic-fixture")],
            [dict(good, after_mode=None)],
        ]:
            with self.subTest():
                with self.assertRaises(ValueError) as captured:
                    review.analyze(changes)
                self.assertNotIn("synthetic-fixture", str(captured.exception))
                self.assertNotIn("../outside", str(captured.exception))
