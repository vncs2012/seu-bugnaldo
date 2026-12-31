import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bugnaldo import catalog, cli


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(tmp) / "user"
        self.repo = Path(tmp) / "repo"
        self.repo.mkdir()
        self.home.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}))
        self.enterContext(contextlib.chdir(self.repo))
        self.target = self.repo / ".agents/skills/seu-bugnaldo-publico"
        self.skill = self.target / "SKILL.md"

    def call(self, *args, error=False):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            rc = cli.main([*args, "--json"])
        self.assertEqual(rc, 2 if error else 0, output.getvalue())
        return json.loads(output.getvalue())

    def test_preview_no_writes_and_project_cycle(self):
        self.assertEqual(self.call("install", "--dry-run")["status"], "install")
        self.assertEqual(self.call("doctor", "--project")["installation"]["status"], "absent")
        self.assertFalse((self.repo / ".agents").exists())
        self.assertEqual(self.call("install", "--codex")["status"], "installed")
        self.assertEqual(self.skill.read_text().splitlines()[1], "name: seu-bugnaldo")
        for path in catalog._SKILL_FILES:
            self.assertTrue((self.target / path).is_file())
        self.assertEqual(self.call("install", "--project")["status"], "current")
        self.assertEqual(self.call("doctor", "--repo", str(self.repo))["installation"]["status"], "current")
        self.assertEqual(self.call("uninstall", "--dry-run")["status"], "remove")
        self.assertTrue(self.skill.exists())
        self.assertEqual(self.call("uninstall")["status"], "removed")
        self.assertFalse(self.target.exists())
        self.assertEqual(self.call("uninstall")["status"], "absent")

    def test_personal_is_explicit_and_separate(self):
        self.call("install", "--global", "--repo", str(self.repo), error=True)
        self.call("install", "--repo", str(self.home), error=True)
        self.call("install", "--global")
        self.assertFalse(self.skill.exists())
        self.assertTrue((self.home / self.skill.relative_to(self.repo)).exists())
        self.assertFalse((self.home / ".codex").exists())
        self.call("install", "--repo", str(self.repo))
        self.call("uninstall", "--global")
        self.assertTrue(self.skill.is_file())

    def test_unowned_and_edited_files_are_protected(self):
        # Evite que umask 0002 bloqueie o teste antes de verificar a autoria.
        for folder in (self.repo / ".agents", self.target.parent, self.target):
            folder.mkdir(mode=0o700)
        self.skill.write_text("local")
        for cmd in ("install", "update", "uninstall"):
            self.call(cmd, error=True)
        self.assertEqual(self.skill.read_text(), "local")
        self.skill.unlink()
        self.target.rmdir()
        self.call("install")
        self.skill.write_text("custom")
        for cmd in ("install", "update", "uninstall"):
            self.call(cmd, error=True)
        self.assertEqual(self.skill.read_text(), "custom")

    def test_update_and_uninstall_preserve_unrelated_files(self):
        self.call("update", error=True)
        self.call("install")
        other = self.target / "custom.txt"
        other.write_text("keep")
        guide = self.target / "references/queue.md"
        original = guide.read_bytes()
        guide.unlink()
        self.assertEqual(self.call("update")["status"], "updated")
        self.assertEqual(guide.read_bytes(), original)
        self.call("uninstall")
        self.assertEqual(other.read_text(), "keep")
        self.assertFalse(self.skill.exists())

    def test_reject_linked_destinations_and_tampered_manifest(self):
        (self.repo / ".agents").symlink_to(self.home)
        self.call("install", error=True)
        self.assertFalse(list(self.home.iterdir()))
        (self.repo / ".agents").unlink()
        self.call("install")
        manifest = self.repo / ".agents" / catalog._SKILL_MANIFEST
        data = json.loads(manifest.read_text())
        data["files"]["../outside"] = "a" * 64
        manifest.write_text(json.dumps(data))
        self.call("uninstall", error=True)
        self.assertTrue(self.skill.exists())

    def test_partial_write_is_rolled_back(self):
        publish = catalog._publish

        def fail(root, path, before, after):
            if path == catalog._SKILL_MANIFEST:
                raise OSError("falha")
            publish(root, path, before, after)

        with patch.object(catalog, "_publish", fail):
            self.call("install", error=True)
        self.assertFalse(self.target.exists())
