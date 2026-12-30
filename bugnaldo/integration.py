"""Coleta e materialização local de mudanças regulares de um lote."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from contextlib import contextmanager
from pathlib import Path

from . import worktrees

_MAX_CHANGES = 2_000
_MAX_FILE = 16 * 1024 * 1024
_MAX_CHANGES_BYTES = 64 * 1024 * 1024
_MAX_TREE_ENTRIES = 100_000
_MAX_TREE_DEPTH = 64
_MAX_TREE_BYTES = 2 * 1024 * 1024 * 1024
_CHUNK = 1024 * 1024
_MODES = {b"100644": 0o644, b"100755": 0o755, b"120000": 0o120000, b"160000": 0o160000}
_EDITABLE = {0o644, 0o755}
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FIELDS = {"task", "path", "before", "after", "before_mode", "after_mode"}


def _path(raw: bytes) -> str:
    name = worktrees._checked_name(raw)
    if len(raw) > 4096 or any(
        part in {"", ".", ".."}
        or part.casefold().rstrip(" .") in {".git", "git~1"}
        or "\\" in part
        or ":" in part
        for part in name.split("/")
    ):
        raise ValueError("Caminho inválido para a integração.")
    return name


def _name(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Caminho inválido para a integração.")
    return _path(value.encode("utf-8"))


def _hash(base: str, size: int):
    digest = hashlib.new("sha1" if len(base) == 40 else "sha256")
    digest.update(f"blob {size}\0".encode("ascii"))
    return digest


def _blob(base: str, mode: int, data: bytes) -> tuple[int, str]:
    digest = _hash(base, len(data))
    digest.update(data)
    return mode, digest.hexdigest()


def _entries(output: bytes, *, index: bool = False) -> dict:
    entries = {}
    for row in output.split(b"\0")[:-1]:
        header, separator, raw = row.partition(b"\t")
        fields = header.split(b" ")
        mode, oid = fields[0], fields[1] if index else fields[2]
        name = _path(raw)
        if not separator or mode not in _MODES or name in entries:
            raise ValueError("Entrada Git inválida para a integração.")
        entries[name] = (_MODES[mode], oid.decode("ascii"))
    if len(entries) > _MAX_TREE_ENTRIES:
        raise ValueError("A árvore Git excede o limite de entradas da integração.")
    return entries


def _baseline(root: Path, base: str) -> dict:
    bare = root / "git"
    output = worktrees._git(bare, "ls-tree", "-rz", "--full-tree", base, git_dir=bare)
    return _entries(output)


def _base_bytes(root: Path, base: str, entry: tuple[int, str]) -> bytes:
    mode, oid = entry
    bare = root / "git"
    size = int(worktrees._git(bare, "cat-file", "-s", oid, git_dir=bare))
    if size > _MAX_FILE:
        raise ValueError("Um arquivo da base excede o limite de tamanho da integração.")
    data = worktrees._git(bare, "cat-file", "blob", oid, git_dir=bare)
    if len(data) != size or _blob(base, mode, data) != entry:
        raise ValueError("Um blob da base diverge do commit.")
    return data


def _identity(info: os.stat_result) -> tuple:
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _file(folder: int, name: str, info: os.stat_result, base: str, keep: bool):
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    with os.fdopen(fd, "rb") as stream:
        if _identity(os.fstat(stream.fileno())) != _identity(info):
            raise ValueError("Um arquivo mudou durante a leitura da integração.")
        if keep and info.st_size > _MAX_FILE:
            raise ValueError("Um arquivo alterado excede o limite de tamanho da integração.")
        git_hash = _hash(base, info.st_size)
        digest = hashlib.sha256()
        retained = bytearray()
        remaining = info.st_size
        while remaining:
            chunk = stream.read(min(remaining, _CHUNK))
            if not chunk:
                raise ValueError("Um arquivo mudou durante a leitura da integração.")
            remaining -= len(chunk)
            git_hash.update(chunk)
            digest.update(chunk)
            if keep:
                retained.extend(chunk)
        if _identity(os.fstat(stream.fileno())) != _identity(info):
            raise ValueError("Um arquivo mudou durante a leitura da integração.")
    mode = 0o755 if info.st_mode & stat.S_IXUSR else 0o644
    return (mode, git_hash.hexdigest()), digest.hexdigest(), bytes(retained)


def _contents(tree: Path, base: str, expected: dict, retain: set[str]) -> tuple[dict, dict, dict]:
    entries = {}
    retained = {}
    inventory = {}
    tree_bytes = retained_bytes = 0

    def read(folder: int, prefix: str, depth: int) -> None:
        nonlocal tree_bytes, retained_bytes
        if depth > _MAX_TREE_DEPTH:
            raise ValueError("A worktree excede o limite de profundidade da integração.")
        directory_info = _identity(os.fstat(folder))
        with os.scandir(folder) as listing:
            for child in listing:
                if not prefix and child.name == ".git":
                    continue
                path = _path(os.fsencode(prefix + child.name))
                info = child.stat(follow_symlinks=False)
                kind = stat.S_IFMT(info.st_mode)
                permissions = stat.S_IMODE(info.st_mode)
                if len(inventory) >= _MAX_TREE_ENTRIES or permissions & 0o7000:
                    raise ValueError("A worktree excede os limites de entradas ou permissões da integração.")

                if kind == stat.S_IFDIR:
                    inventory[path] = (kind, permissions, None)
                    child_fd = os.open(child.name, _DIR_FLAGS, dir_fd=folder)
                    try:
                        if _identity(os.fstat(child_fd)) != _identity(info):
                            raise ValueError("Uma pasta mudou durante a leitura da integração.")
                        read(child_fd, path + "/", depth + 1)
                    finally:
                        os.close(child_fd)
                    if expected.get(path, (None,))[0] == 0o160000:
                        entries[path] = expected[path]
                elif kind == stat.S_IFLNK and expected.get(path, (None,))[0] == 0o120000:
                    data = os.fsencode(os.readlink(child.name, dir_fd=folder))
                    entries[path] = _blob(base, 0o120000, data)
                    inventory[path] = (kind, permissions, hashlib.sha256(data).hexdigest())
                elif kind == stat.S_IFREG and info.st_nlink == 1:
                    tree_bytes += info.st_size
                    keep = path in retain
                    retained_bytes += info.st_size if keep else 0
                    if tree_bytes > _MAX_TREE_BYTES or retained_bytes > _MAX_CHANGES_BYTES:
                        raise ValueError("A worktree excede o limite de bytes da integração.")
                    entries[path], digest, data = _file(folder, child.name, info, base, keep)
                    inventory[path] = (kind, permissions, digest)
                    if keep:
                        retained[path] = data
                else:
                    raise ValueError(f"Arquivo incompatível com a integração: {path}.")

                current = os.stat(child.name, dir_fd=folder, follow_symlinks=False)
                if _identity(current) != _identity(info):
                    raise ValueError("Uma entrada mudou durante a leitura da integração.")
        if _identity(os.fstat(folder)) != directory_info:
            raise ValueError("Uma pasta mudou durante a leitura da integração.")

    tree_fd = os.open(tree, _DIR_FLAGS)
    try:
        read(tree_fd, "", 0)
    finally:
        os.close(tree_fd)
    return entries, retained, inventory


def _observe(root: Path, task: str, base: str, retain: set[str]) -> tuple:
    tree, admin, _ = worktrees._verified_tree(root, task, base)
    index = worktrees._digest(admin / "index")
    _, staged_digest = worktrees._verify_index(tree, admin, base)
    staged = _entries(
        worktrees._git(tree, "ls-files", "--stage", "-z", git_dir=admin, worktree=tree), index=True
    )
    baseline = _baseline(root, base)
    entries, retained, inventory = _contents(tree, base, baseline, retain)
    worktrees._verified_tree(root, task, base)
    if worktrees._digest(admin / "index") != index:
        raise ValueError("O índice Git mudou durante a leitura da integração.")
    return baseline, entries, retained, inventory, staged, staged_digest


def _difference(first: dict, second: dict) -> set[str]:
    return {path for path in first.keys() | second.keys() if first.get(path) != second.get(path)}


def _check_paths(paths: set[str]) -> None:
    for path in paths:
        parent = path.rpartition("/")[0]
        while parent:
            if parent in paths:
                raise ValueError("A integração contém mudanças sobrepostas em arquivo e pasta.")
            parent = parent.rpartition("/")[0]


def collect(root: Path, base: str, changed: dict[str, list[str]]) -> list[dict]:
    """Lê os bytes e modos das alterações efetivas reportadas pelas worktrees."""
    worktrees._validate_commit(base)
    result = []
    written = set()
    total = 0
    try:
        root = worktrees._private_root(root)
        for task, names in sorted(changed.items()):
            worktrees._task_id(task)
            paths = {_name(name) for name in names}
            if len(paths) != len(names) or len(paths) + len(result) > _MAX_CHANGES:
                raise ValueError("A integração contém caminhos duplicados ou excede o limite de mudanças.")
            baseline, entries, retained, _, staged, _ = _observe(root, task, base, paths)
            modified = _difference(baseline, entries)
            staged_paths = _difference(baseline, staged)
            if modified | staged_paths != paths:
                raise ValueError(f"Os caminhos da tarefa mudaram durante a integração: {task}.")
            if any(staged.get(path) != entries.get(path) for path in staged_paths):
                raise ValueError(f"O índice da tarefa diverge da worktree: {task}.")
            if written & modified:
                raise ValueError("A integração contém mudanças de tarefas no mesmo caminho.")
            written |= modified
            _check_paths(written)
            _check_paths(set(entries))
            for path in sorted(modified):
                prior = baseline.get(path)
                current = entries.get(path)
                if any(entry and entry[0] not in _EDITABLE for entry in (prior, current)):
                    raise ValueError(f"A integração aceita alterações apenas em arquivos regulares: {path}.")
                before = _base_bytes(root, base, prior) if prior else None
                after = retained.get(path)
                total += len(before or b"") + len(after or b"")
                if total > _MAX_CHANGES_BYTES:
                    raise ValueError("As mudanças excedem o limite de bytes da integração.")
                result.append(
                    {
                        "task": task,
                        "path": path,
                        "before": before,
                        "after": after,
                        "before_mode": prior[0] if prior else None,
                        "after_mode": current[0] if current else None,
                    }
                )
    except (OSError, KeyError, TypeError, RuntimeError) as exc:
        raise ValueError(f"Não foi possível coletar as mudanças do lote: {exc}.") from exc
    return result


def _expected(base: str, baseline: dict, changes: list[dict]) -> dict:
    if len(changes) > _MAX_CHANGES:
        raise ValueError("A integração excede o limite de mudanças.")
    paths = set()
    total = 0
    expected = baseline.copy()
    for change in changes:
        if not isinstance(change, dict) or change.keys() != _FIELDS:
            raise ValueError("Mudança inválida para a integração.")
        worktrees._task_id(change["task"])
        path = _name(change["path"])
        if path in paths:
            raise ValueError("A integração contém mudanças duplicadas.")
        paths.add(path)
        entries = []
        for side in ("before", "after"):
            data, mode = change[side], change[f"{side}_mode"]
            if data is None and mode is None:
                entries.append(None)
                continue
            if not isinstance(data, bytes) or mode not in _EDITABLE or len(data) > _MAX_FILE:
                raise ValueError("Conteúdo ou modo inválido para a integração.")
            total += len(data)
            entries.append(_blob(base, mode, data))
        prior, current = entries
        if total > _MAX_CHANGES_BYTES or baseline.get(path) != prior or prior == current:
            raise ValueError(f"Mudança incompatível com a base da integração: {path}.")
        if current is None:
            del expected[path]
        else:
            expected[path] = current
    _check_paths(paths)
    _check_paths(set(expected))
    return expected


@contextmanager
def _parent(tree_fd: int, path: str, create: bool):
    *parts, name = path.split("/")
    fd = os.dup(tree_fd)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, name
    finally:
        os.close(fd)


def materialize(repo: Path, dest: Path, base: str, changes: list[dict]) -> Path:
    """Cria uma nova worktree com as mudanças, mantendo o índice do commit base."""
    worktrees._validate_commit(base)
    try:
        repo = worktrees._source(repo)
        common = worktrees._git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
        dest = dest.parent.resolve(strict=True) / dest.name
        if dest.is_relative_to(repo) or dest.is_relative_to(
            Path(os.fsdecode(common.rstrip(b"\n"))).resolve()
        ):
            raise ValueError("A candidata precisa ficar fora do repositório de origem.")
        dest.mkdir(mode=0o700)
        worktrees.create(repo, dest, ["combined"], base)
        tree = dest / "trees" / "combined"
        tree_fd = os.open(tree, _DIR_FLAGS)
        try:
            baseline, entries, _, _, staged, _ = _observe(dest, "combined", base, set())
            if baseline != entries or baseline != staged:
                raise ValueError("O checkout ou índice da candidata diverge do commit base.")
            _expected(base, baseline, changes)
            info = os.fstat(tree_fd)
            if [info.st_dev, info.st_ino] != worktrees._identity(tree):
                raise ValueError("A worktree candidata mudou durante a preparação.")
            for change in sorted(changes, key=lambda item: item["path"]):
                path, after = change["path"], change["after"]
                with _parent(tree_fd, path, change["before"] is None) as (folder, name):
                    if change["before"] is not None:
                        os.unlink(name, dir_fd=folder)
                    if after is not None:
                        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                        fd = os.open(name, flags, 0o600, dir_fd=folder)
                        with os.fdopen(fd, "wb") as stream:
                            stream.write(after)
                            os.fchmod(fd, change["after_mode"])
        finally:
            os.close(tree_fd)
        verify(dest, base, changes)
        return tree
    except (OSError, KeyError, TypeError, RuntimeError) as exc:
        raise ValueError(f"Não foi possível preparar a candidata da integração: {exc}.") from exc


def verify(dest: Path, base: str, changes: list[dict]) -> str:
    """Confere conteúdo, modos e índice da candidata e retorna sua impressão digital."""
    worktrees._validate_commit(base)
    try:
        dest = worktrees._private_root(dest)
        baseline, entries, _, inventory, staged, staged_digest = _observe(dest, "combined", base, set())
        if staged != baseline:
            raise ValueError("O índice Git da candidata diverge do commit base.")
        if entries != _expected(base, baseline, changes):
            raise ValueError("Os arquivos da candidata divergem das mudanças esperadas.")
        for change in changes:
            if change["after"] is not None and inventory[change["path"]][1] != change["after_mode"]:
                raise ValueError("O modo de um arquivo alterado na candidata diverge do esperado.")
        raw = json.dumps([base, staged_digest, inventory], ensure_ascii=False, sort_keys=True).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()
    except (OSError, KeyError, TypeError, RuntimeError) as exc:
        raise ValueError(f"Não foi possível verificar a candidata da integração: {exc}.") from exc
