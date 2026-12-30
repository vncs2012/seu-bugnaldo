import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bugnaldo.worktrees import create, head, inspect


@unittest.skipUnless(shutil.which("git"), "Git é necessário para os testes de worktree")
class WorktreesTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="bugnaldo git ")
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        home = self.scratch / "home"
        home.mkdir()
        codex = self.scratch / "codex"
        codex.mkdir()
        env = {
            "PATH": os.environ["PATH"],
            "HOME": os.fspath(home),
            "CODEX_HOME": os.fspath(codex),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.env = env
        temp_env = patch.dict(os.environ, env, clear=True)
        temp_env.start()
        self.addCleanup(temp_env.stop)
        self.repo = self.scratch / "origem"
        self.repo.mkdir()
        self.git(self.repo, "init", "--template=", "-q", "-b", "main")
        self.git(self.repo, "config", "user.name", "Autor sintético")
        self.git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / "base.txt").write_text("base\n")
        (self.repo / "rename.txt").write_text("rename\n")
        (self.repo / ".gitignore").write_text("*.ignored\n")
        (self.repo / ".gitattributes").write_text("base.txt filter=marker diff=marker\n")
        self.git(self.repo, "add", ".")
        self.git(self.repo, "commit", "-qm", "base sintética")
        self.root = self.scratch / "laboratório externo"
        self.root.mkdir(mode=0o700)

    def git(self, directory, *args, data=None):
        return subprocess.check_output(
            ["git", "-C", os.fspath(directory), *args], env=self.env, input=data, stderr=subprocess.PIPE
        ).strip()

    def prepare(self, *ids):
        base = head(self.repo)
        create(self.repo, self.root, list(ids or ["task_a"]), base)
        return base, self.root / "trees" / (ids[0] if ids else "task_a")

    def snapshot(self):
        return {
            path.relative_to(self.repo): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in self.repo.rglob("*")
            if path.is_file()
        }

    def test_creates_detached_worktrees_with_only_head_and_leaves_origin_untouched(self):
        marker = self.scratch / "filter-executed"
        command = f'touch "{marker}"; cat'
        self.git(self.repo, "config", "filter.marker.smudge", command)
        self.git(self.repo, "config", "diff.marker.command", command)
        self.git(self.repo, "config", "--global", "filter.marker.smudge", command)
        self.git(self.repo, "config", "--global", "diff.marker.command", command)
        self.git(self.repo, "remote", "add", "origin", "https://example.invalid/private.git")
        (self.repo / "base.txt").write_text("dirty worktree\n")
        (self.repo / "untracked.txt").write_text("untracked\n")
        (self.repo / "staged.txt").write_text("index only\n")
        self.git(self.repo, "add", "staged.txt")
        before = self.snapshot()

        base, tree = self.prepare("task_a", "task-b")
        other = self.root / "trees" / "task-b"
        self.assertEqual((tree / "base.txt").read_text(), "base\n")
        self.assertFalse((tree / "staged.txt").exists())
        self.assertFalse((tree / "untracked.txt").exists())
        for worktree in (tree, other):
            self.assertEqual(self.git(worktree, "rev-parse", "HEAD").decode(), base)
            self.assertEqual(self.git(worktree, "rev-parse", "--abbrev-ref", "HEAD"), b"HEAD")
            self.assertEqual(self.git(worktree, "remote"), b"")
        self.assertEqual(inspect(self.root, "task_a", base), [])
        self.assertFalse(marker.exists())
        self.assertEqual(self.snapshot(), before)

    def test_lists_changes_with_spaces_ignores_renames_and_deletions(self):
        base, tree = self.prepare()
        self.git(tree, "mv", "rename.txt", "new name.txt")
        (tree / "base.txt").write_text("changed text\n")
        (tree / ".gitattributes").unlink()
        (tree / "scratch.ignored").write_text("ignored\n")
        (tree / "untracked folder").mkdir()
        (tree / "untracked folder" / "item.txt").write_text("item\n")
        (tree / "staged.txt").write_text("staged\n")
        self.git(tree, "add", "staged.txt")
        self.assertEqual(
            inspect(self.root, "task_a", base),
            [
                ".gitattributes",
                "base.txt",
                "new name.txt",
                "rename.txt",
                "scratch.ignored",
                "staged.txt",
                "untracked folder/item.txt",
            ],
        )

    def test_rejects_tree_replacement_and_preserves_replacement(self):
        base, tree = self.prepare()
        old = tree.with_name("previous")
        tree.rename(old)
        shutil.copytree(old, tree)
        with self.assertRaisesRegex(ValueError, "substituído"):
            inspect(self.root, "task_a", base)
        self.assertTrue(tree.exists())
        self.assertTrue(old.exists())

    def test_rejects_git_pointer_replacement_and_head_change(self):
        base, tree = self.prepare()
        pointer = tree / ".git"
        correct = pointer.read_bytes()
        pointer.write_bytes(b"gitdir: ../../.git\n")
        with self.assertRaisesRegex(ValueError, "metadados"):
            inspect(self.root, "task_a", base)
        pointer.write_bytes(correct)
        (self.root / "git" / "worktrees" / "task_a" / "HEAD").write_text("ref: refs/heads/base\n")
        with self.assertRaisesRegex(ValueError, "HEAD"):
            inspect(self.root, "task_a", base)

    def test_accepts_local_symlink_and_rejects_links_outside_tree(self):
        base, tree = self.prepare()
        link = tree / "link"
        link.symlink_to("base.txt")
        self.assertEqual(inspect(self.root, "task_a", base), ["link"])
        link.unlink()
        link.symlink_to("../../git")
        with self.assertRaisesRegex(ValueError, "Link simbólico inseguro"):
            inspect(self.root, "task_a", base)

    def test_rejects_hidden_or_missing_index_entries(self):
        base, tree = self.prepare()
        self.git(tree, "update-index", "--assume-unchanged", "base.txt")
        with self.assertRaisesRegex(ValueError, "índice Git contém"):
            inspect(self.root, "task_a", base)
        self.git(tree, "update-index", "--no-assume-unchanged", "base.txt")
        self.git(tree, "update-index", "--cacheinfo", f"100644,{'f' * len(base)},base.txt")
        with self.assertRaisesRegex(ValueError, "objetos ausentes"):
            inspect(self.root, "task_a", base)

    def test_rejects_non_utf8_and_control_names_without_reporting_them(self):
        base, tree = self.prepare()
        for name, message in ((b"secret-\xff", "fora de UTF-8"), (b"secret-\n", "controle")):
            raw_path = os.fsencode(tree) + b"/" + name
            with open(raw_path, "xb"):
                pass
            with self.assertRaisesRegex(ValueError, message) as caught:
                inspect(self.root, "task_a", base)
            self.assertNotIn("secret", str(caught.exception))
            os.unlink(raw_path)

    def test_rejects_subdirectory_source_and_laboratory_inside_origin(self):
        inside = self.repo / "inside"
        inside.mkdir(mode=0o700)
        base = head(self.repo)
        with self.assertRaisesRegex(ValueError, "raiz"):
            head(inside)
        with self.assertRaisesRegex(ValueError, "fora do checkout"):
            create(self.repo, inside, ["task_a"], base)
        self.assertEqual(list(inside.iterdir()), [])

    def test_rejects_local_config_changes_before_running_diff(self):
        base, tree = self.prepare()
        marker = self.scratch / "fsmonitor-executed"
        self.git(tree, "config", "core.fsmonitor", os.fspath(marker))
        with self.assertRaisesRegex(ValueError, "configuração"):
            inspect(self.root, "task_a", base)
        self.assertFalse(marker.exists())

    def test_snapshot_omits_previous_commit_and_deleted_blob(self):
        earlier = head(self.repo)
        old_blob = self.git(self.repo, "rev-parse", "HEAD:rename.txt").decode()
        self.git(self.repo, "rm", "rename.txt")
        self.git(self.repo, "commit", "-qm", "remove synthetic file")
        base, tree = self.prepare()
        self.assertEqual(self.git(tree, "rev-list", "HEAD").decode(), base)
        self.assertEqual(inspect(self.root, "task_a", base), [])
        for oid in (earlier, old_blob):
            with self.assertRaises(subprocess.CalledProcessError):
                self.git(tree, "cat-file", "-e", oid)

    def test_status_ignores_timestamp_only_changes_without_writing_index(self):
        base, tree = self.prepare()
        index = self.root / "git" / "worktrees" / "task_a" / "index"
        before = index.read_bytes()
        os.utime(tree / "base.txt", (1, 1))
        self.assertEqual(inspect(self.root, "task_a", base), [])
        self.assertEqual(index.read_bytes(), before)

    def test_gitlinks_remain_uninitialized_and_nested_git_metadata_is_rejected(self):
        fake_gitlink = "a" * len(head(self.repo))
        self.git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{fake_gitlink},module")
        self.git(self.repo, "commit", "-qm", "add synthetic gitlink")
        base, tree = self.prepare()
        module = tree / "module"
        self.assertTrue(module.is_dir())
        self.assertEqual(inspect(self.root, "task_a", base), [])
        (module / "untracked.txt").write_text("local file\n")
        self.assertIn("module/untracked.txt", inspect(self.root, "task_a", base))
        (module / ".git").write_text("gitdir: elsewhere\n")
        with self.assertRaisesRegex(ValueError, "Metadados Git inesperados"):
            inspect(self.root, "task_a", base)

    def test_rejects_index_checksum_mismatch(self):
        base, _ = self.prepare()
        path = self.root / "git" / "worktrees" / "task_a" / "index"
        original = path.read_bytes()
        path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, "integridade do índice"):
            inspect(self.root, "task_a", base)
