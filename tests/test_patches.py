import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bugnaldo import integration, patches, worktrees


@unittest.skipUnless(shutil.which("git"), "Git é necessário para os testes de patch")
class PatchesTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="bugnaldo test patches ", dir="/tmp")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        home, codex = self.scratch / "home", self.scratch / "codex"
        home.mkdir()
        codex.mkdir()
        env = patch.dict(
            os.environ,
            {
                "PATH": os.environ["PATH"],
                "HOME": os.fspath(home),
                "CODEX_HOME": os.fspath(codex),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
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
        (self.repo / ".gitignore").write_bytes(b"*.ignored\n")
        (self.repo / "texto original").write_bytes(b"antes")
        (self.repo / "binary").write_bytes(b"antes\0")
        (self.repo / "delete").write_bytes(b"delete")
        (self.repo / "exec").write_bytes(b"exec\n")
        (self.repo / "unrelated").write_bytes(b"unrelated\n")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-qm", "base sintética")
        self.base = worktrees.head(self.repo)
        self.root = self.scratch / "lote"
        self.root.mkdir(mode=0o700)
        worktrees.create(self.repo, self.root, ["task"], self.base)
        self.tree = self.root / "trees" / "task"
        (self.tree / "texto original").write_bytes(b"depois")
        (self.tree / "binary").write_bytes(b"depois\0\xff")
        (self.tree / "delete").unlink()
        (self.tree / "exec").chmod(0o755)
        (self.tree / "pasta nova").mkdir()
        (self.tree / "pasta nova" / "edição.ignored").write_bytes(b"")
        (self.tree / "não rastreado").write_bytes(b"novo\n")
        self.changes = integration.collect(
            self.root, self.base, {"task": worktrees.inspect(self.root, "task", self.base)}
        )

    def git(self, directory, *args, input_data=None):
        return subprocess.run(
            ["git", "-C", os.fspath(directory), *args],
            input=input_data,
            capture_output=True,
            check=True,
        ).stdout

    def snapshot(self, root):
        return {
            item.relative_to(root): (item.read_bytes(), item.stat().st_mode, item.stat().st_mtime_ns)
            for item in root.rglob("*")
            if item.is_file() and not item.is_symlink()
        }

    def test_round_trip_reproducible_and_does_not_touch_inputs(self):
        dest = self.scratch / "candidata"
        integration.materialize(self.repo, dest, self.base, self.changes)
        original = {root: self.snapshot(root) for root in (self.repo, self.root, dest)}

        result = patches.build(self.repo, self.base, self.changes)
        self.assertEqual(result, patches.build(self.repo, self.base, list(reversed(self.changes))))
        self.assertIn(b"GIT binary patch", result)
        self.assertIn(b"\\ No newline at end of file", result)
        self.assertIn(b"old mode 100644\nnew mode 100755\n", result)
        patches.check_origin(self.repo, self.base, result)
        self.assertEqual(original, {root: self.snapshot(root) for root in original})

        applied = self.root / "trees" / "task"
        self.git(applied, "reset", "--hard", self.base)
        self.git(applied, "clean", "-fdx")
        self.git(applied, "apply", "-", input_data=result)
        for change in self.changes:
            file = applied / change["path"]
            with self.subTest(path=change["path"]):
                if change["after"] is None:
                    self.assertFalse(file.exists())
                else:
                    self.assertEqual(file.read_bytes(), change["after"])
                    actual_mode = 0o755 if file.stat().st_mode & stat.S_IXUSR else 0o644
                    self.assertEqual(actual_mode, change["after_mode"])

    def test_only_affected_index_and_checkout_paths_must_be_clean(self):
        result = patches.build(self.repo, self.base, self.changes)
        unrelated = self.repo / "unrelated"
        unrelated.write_bytes("alteração preparada".encode())
        self.git(self.repo, "add", "unrelated")
        unrelated.write_bytes("alteração fora do índice".encode())
        (self.repo / "new.ignored").write_bytes("mudança ignorada".encode())
        unrelated_folder = self.repo / "pasta nova"
        unrelated_folder.mkdir()
        (unrelated_folder / "vizinho").write_bytes("mudança na pasta de uma adição".encode())
        before = self.snapshot(self.repo)
        patches.check_origin(self.repo, self.base, result)
        self.assertEqual(before, self.snapshot(self.repo))

        original = self.repo / "texto original"
        original.write_bytes("alteração preparada".encode())
        self.git(self.repo, "add", "texto original")
        original.write_bytes(b"antes")
        with self.assertRaisesRegex(ValueError, "mudanças locais no índice"):
            patches.check_origin(self.repo, self.base, result)
        self.git(self.repo, "reset", "-q", "HEAD", "--", "texto original")

        self.git(self.repo, "update-index", "--assume-unchanged", "texto original")
        original.write_bytes("alteração que status ignora".encode())
        with self.assertRaisesRegex(ValueError, "mudanças locais"):
            patches.check_origin(self.repo, self.base, result)
        self.git(self.repo, "update-index", "--no-assume-unchanged", "texto original")
        with self.assertRaisesRegex(ValueError, "mudanças locais no checkout"):
            patches.check_origin(self.repo, self.base, result)
        original.write_bytes(b"antes")

        for name in ("pasta nova/edição.ignored", "não rastreado"):
            with self.subTest(path=name):
                collision = self.repo / name
                collision.write_bytes(b"")
                with self.assertRaisesRegex(ValueError, "mudanças locais no checkout"):
                    patches.check_origin(self.repo, self.base, result)
                collision.unlink()

        (self.repo / "delete").unlink()
        with self.assertRaisesRegex(ValueError, "mudanças locais no checkout"):
            patches.check_origin(self.repo, self.base, result)

    def test_rejects_invalid_base_and_incompatible_patch(self):
        result = patches.build(self.repo, self.base, self.changes)
        with self.assertRaises(ValueError):
            patches.check_origin(self.repo, self.base, b"texto invalido")

        fake_context = result.replace(b"-antes\n", b"-alheio\n")
        self.assertNotEqual(result, fake_context)
        with self.assertRaisesRegex(ValueError, "Git falhou em apply"):
            patches.check_origin(self.repo, self.base, fake_context)

        invalid = [{**self.changes[0], "before": b"diferente da base"}]
        with self.assertRaisesRegex(ValueError, "incompatível com a base"):
            patches.build(self.repo, self.base, invalid)

        self.git(self.repo, "commit", "--allow-empty", "-qm", "outro HEAD")
        with self.assertRaisesRegex(ValueError, "HEAD da origem mudou"):
            patches.check_origin(self.repo, self.base, result)

    def test_checks_origin_without_running_configured_git_filters(self):
        result = patches.build(self.repo, self.base, self.changes)
        (self.repo / ".gitattributes").write_bytes(b"binary filter=fixture\n")
        self.git(self.repo, "config", "filter.fixture.clean", "touch marcador; cat")
        self.git(self.repo, "config", "filter.fixture.smudge", "touch marcador; cat")
        before = self.snapshot(self.repo)
        patches.check_origin(self.repo, self.base, result)
        self.assertEqual(before, self.snapshot(self.repo))
        self.assertFalse((self.repo / "marcador").exists())

    def test_empty_changes_produce_empty_patch(self):
        self.assertEqual(patches.build(self.repo, self.base, []), b"")
        patches.check_origin(self.repo, self.base, b"")
