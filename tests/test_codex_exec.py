import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bugnaldo.codex_exec import CodexExecutionError, execute


@unittest.skipUnless(sys.platform == "linux", "O adaptador requer Linux")
class CodexExecTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="bugnaldo-exec-test-", dir="/tmp")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.repo = root / "repo com espaço"
        self.repo.mkdir()
        self.bin = root / "bin"
        self.bin.mkdir()
        self.env = {
            "HOME": str(root / "home"),
            "CODEX_HOME": str(root / "home" / ".codex"),
            "PATH": str(self.bin),
            "UNRELATED_SECRET": "credencial-sintetica-ambiente",
        }
        self.packet = {
            "id": "01",
            "role": "test",
            "agent": "check",
            "responsibility": "verificar a leitura",
            "context": {"mission": "validar", "sources": [{"path": "notes.md", "text": "texto restrito"}]},
            "code_access": "read-only",
            "scope": [],
            "revision": "revisao-01",
        }

    def fake(self, script):
        binary = self.bin / "codex"
        binary.write_text(f"#!{sys.executable}\n{script}", encoding="utf-8")
        binary.chmod(0o700)

    def run_adapter(self, timeout=10):
        with patch.dict(os.environ, self.env, clear=True):
            return execute(self.repo, self.packet, timeout=timeout)

    def fake_response(self, response, events=b""):
        self.fake(
            "import pathlib, sys\n"
            f"sys.stdout.buffer.write({events!r})\n"
            "sys.stdin.read()\n"
            "output = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
            f"output.write_text({response!r}, encoding='utf-8')\n"
        )

    def test_cli_receives_single_role_and_does_not_inherit_arbitrary_environment(self):
        for access, sandbox in (("read-only", "read-only"), ("scoped-edit", "workspace-write")):
            with self.subTest(access=access):
                self.packet["code_access"] = access
                self.packet["scope"] = ["src/futuro.py"] if access == "scoped-edit" else []
                self.fake(
                    "import json, os, pathlib, sys\n"
                    "args = sys.argv[1:]\n"
                    "assert args[:3] == ['-a', 'never', 'exec']\n"
                    "assert args[-1] == '-'\n"
                    "assert pathlib.Path(args[args.index('--cd') + 1]) == pathlib.Path.cwd()\n"
                    f"assert args[args.index('--sandbox') + 1] == {sandbox!r}\n"
                    "assert args[args.index('--web-search') + 1] == 'disabled'\n"
                    "for flag in ('--ephemeral', '--no-subagents', '--no-read-memories', "
                    "'--ignore-user-config', '--skip-git-repo-check', '--json'):\n"
                    "    assert flag in args\n"
                    "assert 'sandbox_workspace_write.exclude_tmpdir_env_var=true' in args\n"
                    "assert 'UNRELATED_SECRET' not in os.environ\n"
                    "assert 'texto restrito' not in ' '.join(args)\n"
                    "raw = sys.stdin.read().split('\\n\\n', 1)[1]\n"
                    "packet = json.loads(raw)\n"
                    "assert raw == json.dumps(packet, ensure_ascii=False, separators=(',', ':'))\n"
                    f"assert packet == {self.packet!r}\n"
                    "schema = pathlib.Path(args[args.index('--output-schema') + 1])\n"
                    "assert os.stat(schema.parent).st_mode & 0o777 == 0o700\n"
                    "assert json.loads(schema.read_text())['additionalProperties'] is False\n"
                    "output = pathlib.Path(args[args.index('--output-last-message') + 1])\n"
                    "output.write_text(json.dumps({'outcome': 'passed', 'summary': 'Verificado', "
                    "'evidence': ['Comando executado com sucesso']}))\n"
                )
                result = self.run_adapter()
                self.assertEqual(result["outcome"], "passed")
                self.assertEqual(result["evidence"], ["Comando executado com sucesso"])

    def test_success_requires_valid_report_with_evidence(self):
        for response in (
            "",
            "erro com dados privados",
            '{"outcome":"passed","outcome":"blocked","summary":"ok","evidence":[]}',
            '{"outcome":"passed","summary":"ok","evidence":[]}',
            '{"outcome":"other","summary":"ok","evidence":["ok"]}',
            '{"outcome":"passed","summary":"ok","evidence":[" "]}',
            json.dumps({"outcome": "passed", "summary": "x" * 501, "evidence": ["ok"]}),
            json.dumps({"outcome": "passed", "summary": "ok", "evidence": ["evidência"] * 9}),
            json.dumps({"outcome": "passed", "summary": "ok", "evidence": ["x" * 501]}),
            json.dumps({"outcome": "passed", "summary": "ok", "evidence": ["ok"], "raw": "data"}),
            json.dumps({"outcome": "passed", "summary": "Bearer credencial-sintetica", "evidence": ["ok"]}),
            "x" * (32 * 1024 + 1),
        ):
            with self.subTest(length=len(response)):
                self.fake_response(response)
                with self.assertRaisesRegex(ValueError, "resultado estruturado"):
                    self.run_adapter()

    def test_reports_that_are_not_success_can_have_empty_evidence(self):
        for outcome in ("blocked", "failed"):
            with self.subTest(outcome=outcome):
                report = {"outcome": outcome, "summary": "A etapa encontrou uma restrição", "evidence": []}
                self.fake_response(json.dumps(report))
                self.assertEqual(self.run_adapter(), report)

    def test_errors_hide_raw_client_output(self):
        self.fake("import sys\nprint('dado privado', file=sys.stderr)\nsys.exit(1)\n")
        with self.assertRaisesRegex(ValueError, "^O Codex CLI falhou"):
            self.run_adapter()

    def test_attaches_only_counts_from_completed_turns(self):
        report = {"outcome": "passed", "summary": "Verificado", "evidence": ["Conferido"]}
        events = (
            b'{"type":"item.completed","item":{"text":"texto restrito"}}\n'
            b'{"type":"turn.completed","usage":{"input_tokens":10,"cached_input_tokens":7,'
            b'"output_tokens":5,"reasoning_output_tokens":2,"private":"texto restrito"}}\n'
        )
        self.fake_response(json.dumps(report), events)
        self.assertEqual(
            self.run_adapter(),
            {
                **report,
                "usage": dict(
                    input_tokens=10, cached_input_tokens=7, output_tokens=5, reasoning_output_tokens=2
                ),
            },
        )

    def test_drains_large_stdout_while_writing_the_prompt(self):
        self.packet["context"]["long_source"] = "z" * (96 * 1024)
        report = {"outcome": "passed", "summary": "Verificado", "evidence": ["Conferido"]}
        self.fake(
            "import pathlib, sys\n"
            "print('x' * (1024 * 1024), flush=True)\n"
            "assert len(sys.stdin.buffer.read()) > 96 * 1024\n"
            'print(\'{"type":"turn.completed","usage":{"input_tokens":9}}\')\n'
            "output = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
            f"output.write_text({json.dumps(report)!r}, encoding='utf-8')\n"
        )
        self.assertEqual(self.run_adapter(), {**report, "usage": {"input_tokens": 9}})

    def test_retains_counts_if_the_process_fails_or_produces_an_invalid_response(self):
        self.fake(
            "import sys\n"
            'print(\'{"type":"turn.completed","usage":{"input_tokens":8}}\')\n'
            "print('texto restrito', file=sys.stderr)\n"
            "sys.exit(3)\n"
        )
        with self.assertRaisesRegex(CodexExecutionError, "^O Codex CLI falhou") as raised:
            self.run_adapter()
        self.assertEqual(raised.exception.usage, {"input_tokens": 8})
        self.assertNotIn("texto restrito", str(raised.exception))

        self.fake_response("inválido", b'{"type":"turn.completed","usage":{"input_tokens":9}}\n')
        with self.assertRaisesRegex(CodexExecutionError, "resultado estruturado") as raised:
            self.run_adapter()
        self.assertEqual(raised.exception.usage, {"input_tokens": 9})

    def test_zero_exit_and_no_response_fails(self):
        self.fake("pass\n")
        with self.assertRaisesRegex(ValueError, "resultado estruturado"):
            self.run_adapter()

    def test_timeout_stops_the_process(self):
        self.fake(
            "import time\n"
            'print(\'{"type":"turn.completed","usage":{"input_tokens":3}}\', flush=True)\n'
            "time.sleep(30)\n"
        )
        with self.assertRaisesRegex(CodexExecutionError, "tempo limite") as raised:
            self.run_adapter(timeout=1)
        self.assertEqual(raised.exception.usage, {"input_tokens": 3})

    def test_rejects_project_configuration_and_unsafe_scopes(self):
        config = self.repo / ".codex"
        config.mkdir()
        for name in ("config.toml", "hooks.json"):
            with self.subTest(name=name):
                candidate = config / name
                candidate.touch()
                with self.assertRaisesRegex(ValueError, "configuração de projeto"):
                    self.run_adapter()
                candidate.unlink()
        link = self.repo / "link.py"
        link.symlink_to(self.repo.parent / "fora.py")
        self.packet["code_access"] = "scoped-edit"
        for scope in ([], ["../fora.py"], ["*"], ["/absolute.py"], ["link.py"], [".git/config"]):
            with self.subTest(scope=scope):
                self.packet["scope"] = scope
                with self.assertRaisesRegex(ValueError, "escopo"):
                    self.run_adapter()

    def test_rejects_binary_resolved_inside_project(self):
        (self.repo / "codex").write_text("invalid", encoding="utf-8")
        (self.repo / "codex").chmod(0o700)
        (self.bin / "codex").symlink_to(self.repo / "codex")
        with self.assertRaisesRegex(ValueError, "PATH fora do projeto"):
            self.run_adapter()

    def test_rejects_secret_from_auth_environment_in_output(self):
        self.env["OPENAI_API_KEY"] = "credencial-sintetica-sem-prefixo"
        report = {"outcome": "blocked", "summary": self.env["OPENAI_API_KEY"], "evidence": []}
        self.fake_response(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "resultado estruturado"):
            self.run_adapter()

    def test_rejects_symlink_instead_of_result(self):
        self.fake(
            "import pathlib, sys\n"
            "output = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
            "output.symlink_to('/dev/null')\n"
        )
        with self.assertRaisesRegex(ValueError, "resultado estruturado"):
            self.run_adapter()
