import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bugnaldo import catalog, discovery


class DoctorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.package = self.root / "bugnaldo"
        self.skill = self.package / "skill"
        for name in catalog._SKILL_FILES:
            path = self.skill / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Guia da skill\n", encoding="utf-8")
        home = self.root / "home"
        codex_home = home / ".codex"
        codex_home.mkdir(parents=True)
        (codex_home / "config.toml").write_text("CONTEUDO-DO-PERFIL", encoding="utf-8")
        for context in (
            patch.dict(os.environ, {"HOME": str(home), "CODEX_HOME": str(codex_home), "PATH": str(self.bin)}),
            patch.object(discovery, "__file__", str(self.package / "discovery.py")),
            patch.object(discovery, "_SETPRIV", str(self.bin / "setpriv")),
            patch("subprocess.Popen", side_effect=AssertionError("Não execute ferramentas no doctor.")),
            patch("os.system", side_effect=AssertionError("Não execute ferramentas no doctor.")),
            patch.object(Path, "home", side_effect=AssertionError("Não consulte o perfil no doctor.")),
            patch.object(discovery, "_local_configs", side_effect=AssertionError("Não abra configurações.")),
        ):
            context.start()
            self.addCleanup(context.stop)

    def executable(self, name):
        demo = self.bin / name
        demo.write_text("#!/bin/false\n", encoding="utf-8")
        demo.chmod(0o755)

    def test_pre_requisitos_detectados_sem_iniciar_programas(self):
        for name in ("git", "codex", "setpriv"):
            self.executable(name)
        with (
            patch.object(discovery.sys, "platform", "linux"),
            patch.object(discovery, "_landlock_abi", return_value=3),
        ):
            result = discovery.doctor()
        self.assertEqual(
            result["readiness"],
            {"python": True, "skill": True, "git": True, "codex": True, "combined_tests": True},
        )
        self.assertEqual(result["issues"], [])
        self.assertTrue(result["tools"]["git"])
        self.assertTrue(result["tools"]["codex"])
        self.assertFalse(result["tools"]["node"])
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertNotIn("CONTEUDO-DO-PERFIL", json.dumps(result))

    def test_faltas_sao_reportadas_independentemente(self):
        (self.skill / "references/integration.md").unlink()
        self.executable("git")
        with (
            patch.object(discovery.sys, "platform", "darwin"),
            patch.object(discovery.sys, "version_info", (3, 10, 9)),
            patch.object(discovery, "_landlock_abi", side_effect=AssertionError),
        ):
            result = discovery.doctor()
        self.assertEqual(result["python"], "3.10.9")
        self.assertEqual(
            result["readiness"],
            {"python": False, "skill": False, "git": True, "codex": False, "combined_tests": False},
        )
        self.assertEqual(len(result["issues"]), 4)
        for label in ("Python 3.11", "skill", "Codex", "Linux"):
            self.assertIn(label, " ".join(result["issues"]))

    def test_referencia_vazia_ou_link_externo_invalida_skill(self):
        path = self.skill / "references/run.md"
        path.write_text("", encoding="utf-8")
        self.assertFalse(discovery._packaged_skill_ready())
        path.unlink()
        path.symlink_to(self.root / "home/.codex/config.toml")
        self.assertFalse(discovery._packaged_skill_ready())

    def test_landlock_e_setpriv_sao_pre_requisitos_distintos(self):
        with patch.object(discovery.sys, "platform", "linux"):
            with patch.object(discovery, "_landlock_abi", side_effect=AssertionError):
                self.assertIn("setpriv", discovery._combined_tests_issue())
            self.executable("setpriv")
            with patch.object(discovery, "_landlock_abi", return_value=2):
                self.assertIn("Landlock ABI 3", discovery._combined_tests_issue())


if __name__ == "__main__":
    unittest.main()
