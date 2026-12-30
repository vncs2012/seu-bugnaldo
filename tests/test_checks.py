from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bugnaldo import checks


class CheckConfigurationTests(unittest.TestCase):
    def test_invalid_argv_and_timeout(self):
        for argv, timeout in [([], 1), ("python3", 1), ([""], 1), (["x", "y\0"], 1), (["x"], 0)]:
            with self.subTest(argv=argv, timeout=timeout):
                result = checks.run_once(Path("."), argv, timeout)
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["reason"], "invalid_check")

    def test_reports_failed_protection_without_executing_the_check(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(checks, "_SETPRIV", "/usr/bin/false"):
                result = checks.run_once(Path(directory), [sys.executable, "-c", "pass"], 3)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "write_protection_unavailable")


class CheckExecutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            capability = checks.run_once(Path(directory), [sys.executable, "-c", "pass"], 5)
        if capability.get("reason") == "write_protection_unavailable":
            raise unittest.SkipTest("Landlock write protection is unavailable")
        if capability["status"] != "passed":
            raise AssertionError(capability)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.base = self.root / "base"
        self.candidate = self.root / "candidate"
        self.external = self.root / "external"
        for path in (self.base, self.candidate, self.external):
            path.mkdir()
        self.command = [sys.executable, "test_example.py"]

    def prepare_pair(self, base: str, candidate: str):
        (self.base / "test_example.py").write_text(base)
        (self.candidate / "test_example.py").write_text(candidate)

    def test_comparison_reuses_literal_argv_and_returns_only_locations(self):
        self.prepare_pair(
            "raise AssertionError('log-must-not-leave-the-copy')\n",
            "import sys\nassert sys.argv[1:] == ['a b', '; exit 42', '$(echo unsafe)', '']\n",
        )
        command = [*self.command, "a b", "; exit 42", "$(echo unsafe)", ""]
        report = checks.compare(self.base, self.candidate, command, 3)
        self.assertEqual(report["classification"], "fixed")
        self.assertEqual(
            report["base"],
            {
                "status": "failed",
                "exit_code": 1,
                "locations": [{"path": "test_example.py", "line": 1}],
            },
        )
        self.assertEqual(report["candidate"], {"status": "passed", "exit_code": 0, "locations": []})
        self.assertNotIn("log-must-not-leave-the-copy", str(report))
        self.assertEqual(
            checks.compare(self.candidate, self.base, command, 3)["classification"], "regression"
        )

    def test_runs_in_clean_copies_and_restricts_external_writes(self):
        marker = self.external / "marker"
        marker.write_text("intacto")
        test = """\
import errno
import os
import sys
from pathlib import Path

marker = Path(sys.argv[1])
home = Path(os.environ["HOME"])
tmp = Path(os.environ["TMPDIR"])
assert home.parent == tmp.parent == Path.cwd().parent
assert not os.environ.get("BUGNALDO_TEST_CREDENTIAL")
assert not os.environ.get("CODEX_HOME")
assert not Path(".git").exists()
assert Path("regular").read_text() == "intacto"

for write in (
    lambda: marker.write_text("changed"),
    lambda: os.truncate(marker, 0),
    lambda: marker.unlink(),
    lambda: marker.rename(marker.parent / "moved"),
    lambda: (marker.parent / "new").mkdir(),
    lambda: (marker.parent / "new").touch(),
    lambda: os.link(marker, "linked"),
):
    try:
        write()
    except OSError as error:
        if error.errno in {errno.EACCES, errno.EPERM, errno.EXDEV}:
            continue
        raise
    raise AssertionError("external write was allowed")

Path("regular").write_text("modified")
Path("created").mkdir()
home.joinpath("config").write_text("isolated")
tmp.joinpath("scratch").write_text("isolated")
"""
        self.prepare_pair(test, test)
        for tree in (self.base, self.candidate):
            (tree / ".git").mkdir()
            os.link(marker, tree / "regular")

        with patch.dict(
            os.environ, {"BUGNALDO_TEST_CREDENTIAL": "synthetic", "CODEX_HOME": str(self.external)}
        ):
            report = checks.compare(self.base, self.candidate, [*self.command, str(marker)], 3)
        self.assertEqual(report["classification"], "passed", report)
        self.assertEqual(marker.read_text(), "intacto")
        self.assertEqual(list(self.external.iterdir()), [marker])
        for tree in (self.base, self.candidate):
            self.assertFalse((tree / "created").exists())
            self.assertEqual((tree / "regular").read_text(), "intacto")

    def test_both_fail_without_claiming_the_failure_is_preexisting(self):
        self.prepare_pair("raise ValueError('first cause')", "raise TypeError('different cause')")
        report = checks.compare(self.base, self.candidate, self.command, 3)
        self.assertEqual(report["classification"], "inconclusive")
        self.assertEqual(report["base"]["status"], "failed")
        self.assertEqual(report["candidate"]["status"], "failed")

    def test_timeout_terminates_the_group_and_is_inconclusive(self):
        self.prepare_pair(
            "import subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])\n"
            "time.sleep(20)\n",
            "pass\n",
        )
        report = checks.compare(self.base, self.candidate, self.command, 1)
        self.assertEqual(report["classification"], "inconclusive")
        self.assertEqual(report["base"]["status"], "timeout")
        self.assertEqual(report["candidate"]["status"], "passed")

    def test_unittest_empty_suite_is_inconclusive(self):
        report = checks.compare(
            self.base,
            self.candidate,
            [sys.executable, "-m", "unittest", "discover"],
            3,
        )
        self.assertEqual(report["classification"], "inconclusive")
        for side in ("base", "candidate"):
            self.assertEqual(report[side]["status"], "error")
            self.assertEqual(report[side]["reason"], "no_tests_detected")
            self.assertIn(report[side]["exit_code"], (0, 5))

    def test_output_is_bounded_and_foreign_or_created_locations_are_discarded(self):
        script = """\
import sys
from pathlib import Path

print("sensitive"*200000, flush=True)
Path("created.py").touch()
for path in (sys.argv[1], "created.py", "missing.py", "test_example.py"):
    print(f'  File "{path}", line 7, in function', flush=True)
raise ValueError("sensitive traceback")
"""
        (self.external / "outside.py").touch()
        self.prepare_pair(script, "pass\n")
        report = checks.compare(
            self.base, self.candidate, [*self.command, str(self.external / "outside.py")], 3
        )
        self.assertEqual(report["classification"], "fixed")
        self.assertEqual(
            report["base"]["locations"],
            [
                {"path": "test_example.py", "line": 7},
                {"path": "test_example.py", "line": 8},
            ],
        )
        self.assertNotIn("sensitive", str(report))

    def test_missing_executable_is_setup_error(self):
        result = checks.run_once(self.base, ["./definitely-missing"], 3)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "executable_unavailable")

    def test_symbolic_links_and_special_files_cause_setup_errors(self):
        (self.base / "outside").symlink_to(self.external, target_is_directory=True)
        os.mkfifo(self.candidate / "special")
        report = checks.compare(self.base, self.candidate, [sys.executable, "-c", "pass"], 3)
        self.assertEqual(report["classification"], "inconclusive")
        for side in ("base", "candidate"):
            self.assertEqual(report[side]["status"], "error")
            self.assertEqual(report[side]["reason"], "unsupported_tree_entry")
