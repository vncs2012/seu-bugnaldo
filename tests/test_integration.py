import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bugnaldo import integration, worktrees


@unittest.skipUnless(shutil.which("git"), "Git é necessário para os testes de integração")
class IntegrationTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="bugnaldo integration ")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        home = self.scratch / "home"
        codex = self.scratch / "codex"
        home.mkdir()
        codex.mkdir()
        env = patch.dict(
            os.environ,
            {
                "PATH": os.environ["PATH"],
                "HOME": os.fspath(home),
                "CODEX_HOME": os.fspath(codex),
                "GIT_CONFIG_NOSYSTEM": "1",
            },
            clear=True,
        )
        env.start()
        self.addCleanup(env.stop)
        self.repo = self.scratch / "origem"
        self.repo.mkdir()
        self.git(self.repo, "init", "--template=", "-q", "-b", "main")
        self.git(self.repo, "config", "user.name", "Autor sintético")
        self.git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / "base").write_bytes(b"base\n\x00")
        (self.repo / "delete").write_bytes(b"delete")
        (self.repo / "exec").write_bytes(b"exec")
        (self.repo / ".gitignore").write_text("*.ignored\n")
        (self.repo / "link").symlink_to("base")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-qm", "base sintética")
        self.base = worktrees.head(self.repo)
        self.root = self.scratch / "lote"
        self.root.mkdir(mode=0o700)
        worktrees.create(self.repo, self.root, ["first", "second"], self.base)
        self.first = self.root / "trees" / "first"
        self.second = self.root / "trees" / "second"
        self.dest = self.root / "candidata"

    def git(self, directory, *args):
        return subprocess.check_output(
            ["git", "-C", os.fspath(directory), *args], stderr=subprocess.PIPE
        ).strip()

    def snapshots(self):
        snapshots = {}
        for root in (self.repo, self.root):
            for item in root.rglob("*"):
                if item.is_file() and not item.is_symlink() and not item.is_relative_to(self.dest):
                    snapshots[item] = (item.read_bytes(), item.stat().st_mtime_ns)
        return snapshots

    def test_collects_binary_deletions_ignored_files_and_modes_in_deterministic_order(self):
        (self.first / "base").write_bytes(b"updated\x00\xff")
        (self.first / "delete").unlink()
        self.git(self.first, "add", "-u")
        (self.second / "exec").chmod(0o755)
        (self.second / "folder").mkdir()
        (self.second / "folder" / "new.ignored").write_bytes(b"")
        (self.repo / "base").write_bytes(b"dirty origin")
        before = self.snapshots()

        changes = integration.collect(
            self.root,
            self.base,
            {
                "second": ["folder/new.ignored", "exec"],
                "first": ["delete", "base"],
            },
        )
        self.assertEqual(
            [
                (c["task"], c["path"], c["before"], c["after"], c["before_mode"], c["after_mode"])
                for c in changes
            ],
            [
                ("first", "base", b"base\n\x00", b"updated\x00\xff", 0o644, 0o644),
                ("first", "delete", b"delete", None, 0o644, None),
                ("second", "exec", b"exec", b"exec", 0o644, 0o755),
                ("second", "folder/new.ignored", None, b"", None, 0o644),
            ],
        )

        tree = integration.materialize(self.repo, self.dest, self.base, changes)
        self.assertEqual(tree, self.dest / "trees" / "combined")
        self.assertEqual((tree / "base").read_bytes(), b"updated\x00\xff")
        self.assertFalse((tree / "delete").exists())
        self.assertEqual((tree / "exec").stat().st_mode & 0o777, 0o755)
        self.assertEqual((tree / "folder" / "new.ignored").read_bytes(), b"")
        self.assertEqual((tree / "link").readlink(), Path("base"))
        self.assertEqual(self.git(tree, "diff", "--cached", "--name-only"), b"")
        proof = integration.verify(self.dest, self.base, changes)
        self.git(tree, "status", "--porcelain")
        self.assertEqual(integration.verify(self.dest, self.base, changes), proof)
        self.assertEqual(self.snapshots(), before)

    def test_rejects_diverging_index_and_new_or_missing_reported_paths(self):
        (self.first / "base").write_bytes(b"staged")
        self.git(self.first, "add", "base")
        (self.first / "base").write_bytes(b"edited again")
        with self.assertRaisesRegex(ValueError, "índice da tarefa diverge"):
            integration.collect(self.root, self.base, {"first": ["base"]})
        self.git(self.first, "reset", "-q", "HEAD", "--", "base")
        (self.first / "unreported.ignored").write_text("hidden\n")
        with self.assertRaisesRegex(ValueError, "caminhos da tarefa mudaram"):
            integration.collect(self.root, self.base, {"first": ["base"]})
        (self.first / "unreported.ignored").unlink()
        with self.assertRaisesRegex(ValueError, "caminhos da tarefa mudaram"):
            integration.collect(self.root, self.base, {"first": ["base", "missing"]})

    def test_rejects_links_oversized_files_and_path_overlap(self):
        (self.first / "added").symlink_to("base")
        with self.assertRaisesRegex(ValueError, "Arquivo incompatível"):
            integration.collect(self.root, self.base, {"first": ["added"]})
        (self.first / "added").unlink()
        (self.first / "added").hardlink_to(self.repo / "delete")
        with self.assertRaisesRegex(ValueError, "Arquivo incompatível"):
            integration.collect(self.root, self.base, {"first": ["added"]})
        (self.first / "added").unlink()
        (self.first / "added").write_bytes(b"large")
        with patch.object(integration, "_MAX_FILE", 4), self.assertRaisesRegex(ValueError, "tamanho"):
            integration.collect(self.root, self.base, {"first": ["added"]})
        (self.second / "added").write_bytes(b"overlap")
        with self.assertRaisesRegex(ValueError, "mesmo caminho"):
            integration.collect(self.root, self.base, {"first": ["added"], "second": ["added"]})
        with self.assertRaisesRegex(ValueError, "Caminho inválido"):
            integration.collect(self.root, self.base, {"first": ["../escape"]})

    def test_verifies_clean_candidate_and_rejects_any_extra_file_or_index_change(self):
        tree = integration.materialize(self.repo, self.dest, self.base, [])
        original = integration.verify(self.dest, self.base, [])
        self.assertEqual(len(original), 64)
        shadow = tree / "extra.ignored"
        shadow.write_bytes(b"ignored by Git")
        with self.assertRaisesRegex(ValueError, "arquivos da candidata"):
            integration.verify(self.dest, self.base, [])
        shadow.unlink()
        changed = tree / "base"
        changed.chmod((changed.stat().st_mode & 0o777) ^ 0o040)
        self.assertNotEqual(original, integration.verify(self.dest, self.base, []))
        self.git(tree, "update-index", "--force-remove", "base")
        with self.assertRaisesRegex(ValueError, "índice Git da candidata"):
            integration.verify(self.dest, self.base, [])

    def test_never_overwrites_existing_or_origin_destinations(self):
        self.dest.mkdir()
        (self.dest / "sentinel").write_bytes(b"keep")
        with self.assertRaises(ValueError):
            integration.materialize(self.repo, self.dest, self.base, [])
        self.assertEqual((self.dest / "sentinel").read_bytes(), b"keep")
        inside = self.repo / "new"
        with self.assertRaisesRegex(ValueError, "fora do repositório"):
            integration.materialize(self.repo, inside, self.base, [])
        self.assertFalse(inside.exists())
