"""Gera e confere patches Git locais para mudanças coletadas na integração."""

from __future__ import annotations

import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import integration, worktrees


@contextmanager
def _scratch(repo: Path):
    common = worktrees._git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    git_dir = Path(os.fsdecode(common.removesuffix(b"\n"))).resolve()
    # Não use TMPDIR do chamador. Ele pode ficar dentro do checkout.
    parent = Path("/tmp").resolve()
    if parent.is_relative_to(repo) or parent.is_relative_to(git_dir):
        raise ValueError("Os arquivos temporários do patch precisam ficar fora do repositório.")
    with tempfile.TemporaryDirectory(prefix="bugnaldo-patch-", dir=parent) as directory:
        yield Path(directory)


def _stage(tree: Path, scratch: Path, base: str, changes: list[dict]) -> None:
    files = []
    for number, change in enumerate(changes):
        if change["after"] is not None:
            file = scratch / str(number)
            file.write_bytes(change["after"])
            files.append(os.fsencode(file))
    objects = iter(
        worktrees._git(
            tree, "hash-object", "-w", "--no-filters", "--stdin-paths", input_data=b"\n".join(files) + b"\n"
        ).splitlines()
        if files
        else []
    )
    entries = []
    for change in changes:
        path, after, mode = change["path"], change["after"], change["after_mode"]
        if after is None:
            header = b"0 " + b"0" * len(base)
        else:
            oid = next(objects, b"")
            if oid.decode("ascii") != integration._blob(base, mode, after)[1]:
                raise ValueError(f"O objeto Git do patch diverge das mudanças: {path}.")
            header = f"100{mode:o}".encode("ascii") + b" " + oid
        entries.append(header + b"\t" + path.encode("utf-8") + b"\0")
    worktrees._git(tree, "update-index", "-z", "--index-info", input_data=b"".join(entries))


def _paths(repo: Path, patch: bytes, *, git_dir: Path | None = None) -> set[str]:
    paths = set()
    for options in ((), ("--reverse",)):
        output = worktrees._git(
            repo, "apply", "--numstat", "-z", *options, "-", git_dir=git_dir, worktree=repo, input_data=patch
        )
        for row in output.split(b"\0")[:-1]:
            _, _, raw = row.split(b"\t", 2)
            paths.add(integration._path(raw))
    if not paths or len(paths) > integration._MAX_CHANGES:
        raise ValueError("O patch Git tem quantidade inválida de caminhos.")
    integration._check_paths(paths)
    return paths


def _apply(tree: Path, patch: bytes, *, git_dir: Path | None = None, check: bool = False) -> None:
    options = ("--check",) if check else ()
    worktrees._git(
        tree, "apply", "--whitespace=nowarn", *options, "-", git_dir=git_dir, worktree=tree, input_data=patch
    )


def build(repo: Path, base: str, changes: list[dict]) -> bytes:
    """Gera o patch e prova sua aplicação no commit base em um checkout isolado."""
    worktrees._validate_commit(base)
    repo = worktrees._source(repo)
    try:
        with _scratch(repo) as scratch:
            isolated = scratch / "isolado"
            isolated.mkdir(mode=0o700)
            worktrees.create(repo, isolated, ["proof"], base)
            tree = isolated / "trees" / "proof"
            baseline = integration._baseline(isolated, base)
            expected = integration._expected(base, baseline, changes)
            if not changes:
                return b""
            wanted = {change["path"] for change in changes}
            entries, before, _ = integration._contents(tree, base, baseline, wanted)
            if entries != baseline or any(before.get(c["path"]) != c["before"] for c in changes):
                raise ValueError("O checkout para verificar o patch diverge do commit base.")

            _stage(tree, scratch, base, sorted(changes, key=lambda item: item["path"]))
            patch = worktrees._git(
                tree,
                "diff",
                "--cached",
                "--binary",
                "--full-index",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                "--no-color",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                "--diff-algorithm=myers",
                "--no-indent-heuristic",
                base,
                "--",
            )
            if _paths(tree, patch) != wanted:
                raise ValueError("Os caminhos do patch Git divergem das mudanças.")
            worktrees._git(tree, "read-tree", base)
            _apply(tree, patch)
            entries, after, _ = integration._contents(tree, base, expected, wanted)
            if entries != expected or any(after.get(c["path"]) != c["after"] for c in changes):
                raise ValueError("O patch Git aplicado diverge dos bytes ou modos esperados.")
            return patch
    except (OSError, KeyError, TypeError, RuntimeError) as exc:
        raise ValueError(f"Não foi possível gerar o patch Git: {exc}.") from exc


def _parents(path: str):
    parent = path.rpartition("/")[0]
    while parent:
        yield parent
        parent = parent.rpartition("/")[0]


def _check_index(repo: Path, baseline: dict, paths: set[str]) -> None:
    output = worktrees._git(repo, "ls-files", "--stage", "-v", "-z", "--")
    parents = {parent for path in paths for parent in _parents(path)}
    seen = set()
    for row in output.split(b"\0")[:-1]:
        header, _, raw = row.partition(b"\t")
        path = os.fsdecode(raw)
        if path not in paths and path not in parents and not any(p in paths for p in _parents(path)):
            continue
        flag, mode, oid, stage = header.split(b" ")
        entry = integration._MODES.get(mode), oid.decode("ascii")
        if flag != b"H" or stage != b"0" or path in seen or entry != baseline.get(path):
            raise ValueError(f"O caminho do patch tem mudanças locais no índice: {path!r}.")
        seen.add(path)
    if (baseline.keys() & paths) - seen:
        raise ValueError("O índice da origem tem remoções locais nos caminhos do patch.")


def _check_files(repo: Path, base: str, baseline: dict, paths: set[str]) -> None:
    tree_fd = os.open(repo, integration._DIR_FLAGS)
    try:
        for path in sorted(paths):
            prior = baseline.get(path)
            try:
                with integration._parent(tree_fd, path, create=False) as (folder, name):
                    info = os.stat(name, dir_fd=folder, follow_symlinks=False)
                    if (
                        prior is None
                        or not stat.S_ISREG(info.st_mode)
                        or info.st_size > integration._MAX_FILE
                    ):
                        raise ValueError(f"O caminho do patch tem mudanças locais no checkout: {path!r}.")
                    entry, _, _ = integration._file(folder, name, info, base, keep=False)
            except FileNotFoundError:
                entry = None
            except OSError as exc:
                raise ValueError(f"O caminho do patch está bloqueado no checkout: {path!r}.") from exc
            if entry != prior:
                raise ValueError(f"O caminho do patch tem mudanças locais no checkout: {path!r}.")
    finally:
        os.close(tree_fd)


def check_origin(repo: Path, base: str, patch: bytes) -> None:
    """Confere HEAD, índice, checkout e aplicabilidade, sem escrever na origem."""
    worktrees._validate_commit(base)
    repo = worktrees._source(repo)
    if worktrees._head(repo) != base:
        raise ValueError("O HEAD da origem mudou antes da exportação do patch.")
    if not patch:
        return
    try:
        with _scratch(repo) as scratch:
            # git apply pode executar filtros clean da origem até com --check.
            # A configuração isolada mantém a checagem restrita ao checkout.
            object_format = "sha1" if len(base) == 40 else "sha256"
            worktrees._git(scratch, "init", "--bare", "--template=", f"--object-format={object_format}", ".")
            paths = _paths(repo, patch, git_dir=scratch)
            baseline = integration._entries(worktrees._git(repo, "ls-tree", "-rz", "--full-tree", base))
            _check_index(repo, baseline, paths)
            _check_files(repo, base, baseline, paths)
            _apply(repo, patch, git_dir=scratch, check=True)
            _check_index(repo, baseline, paths)
            _check_files(repo, base, baseline, paths)
            if worktrees._head(repo) != base:
                raise ValueError("O HEAD da origem mudou durante a exportação do patch.")
    except OSError as exc:
        raise ValueError(f"Não foi possível conferir o patch Git na origem: {exc}.") from exc
