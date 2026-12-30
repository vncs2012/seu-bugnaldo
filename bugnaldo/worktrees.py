"""Worktrees detached em um repositório Git local isolado."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import unicodedata
from pathlib import Path

_TASK_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_GIT_OPTIONS = (
    "--no-replace-objects",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "core.attributesFile=/dev/null",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.untrackedCache=false",
    "-c",
    "core.splitIndex=false",
    "-c",
    "core.ignoreStat=false",
    "-c",
    "core.checkStat=default",
    "-c",
    "core.trustctime=true",
    "-c",
    "gc.auto=0",
    "-c",
    "maintenance.auto=false",
    "-c",
    "protocol.allow=never",
    "-c",
    "worktree.useRelativePaths=false",
)


def _git(
    location: Path,
    *args: str,
    git_dir: Path | None = None,
    worktree: Path | None = None,
    input_data: bytes | None = None,
    stdin=None,
    stdout=subprocess.PIPE,
) -> bytes:
    command = ["git", *_GIT_OPTIONS, "-C", os.fspath(location)]
    if git_dir is not None:
        command.append(f"--git-dir={git_dir}")
    if worktree is not None:
        command.append(f"--work-tree={worktree}")
    command.extend(args)
    env = {
        "PATH": os.defpath,
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_ALLOW_PROTOCOL": "",
    }
    try:
        result = subprocess.run(
            command,
            env=env,
            input=input_data,
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"Git excedeu o tempo limite em {args[0]}.") from exc
    except OSError as exc:
        raise ValueError(f"Não foi possível executar Git: {exc.strerror}.") from exc
    if result.returncode:
        raise ValueError(f"Git falhou em {args[0]} com código {result.returncode}.")
    return result.stdout or b""


def _validate_commit(commit: str) -> None:
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise ValueError("Informe o identificador completo do commit Git.")


def _source(repo: Path) -> Path:
    try:
        repo = repo.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("O repositório de origem não está acessível.") from exc
    if not repo.is_dir() or not (repo / ".git").exists():
        raise ValueError("Informe a raiz de um repositório Git local com checkout.")
    top = _git(repo, "rev-parse", "--show-toplevel").removesuffix(b"\n")
    if os.fsdecode(top) != os.fspath(repo):
        raise ValueError("Informe a raiz de um repositório Git local com checkout.")
    return repo


def _head(repo: Path) -> str:
    commit = os.fsdecode(_git(repo, "rev-parse", "--verify", "HEAD^{commit}")).strip()
    _validate_commit(commit)
    return commit


def head(repo: Path) -> str:
    """Retorna o identificador completo do commit HEAD do checkout informado."""
    return _head(_source(repo))


def _identity(path: Path) -> list[int]:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"Diretório Git ou worktree inválido: {path}.")
    return [info.st_dev, info.st_ino]


def _private_root(root: Path) -> Path:
    _identity(root)
    info = root.lstat()
    if stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.getuid():
        raise ValueError("O diretório do laboratório precisa pertencer ao usuário e ter modo 0700.")
    root = root.resolve(strict=True)
    if any(char in os.fspath(root) for char in "\r\n"):
        raise ValueError("O caminho do laboratório não pode conter quebras de linha.")
    return root


def _regular(path: Path) -> bytes:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Arquivo de metadados Git inválido: {path}.")
    return path.read_bytes()


def _digest(path: Path) -> str:
    return hashlib.sha256(_regular(path)).hexdigest()


def _task_id(task_id: str) -> None:
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        raise ValueError("Identificador de tarefa inválido para uma worktree.")


def _checked_name(name: bytes) -> str:
    try:
        decoded = name.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("A worktree contém um caminho com nome fora de UTF-8.") from exc
    if any(unicodedata.category(char) in ("Cc", "Cf") for char in decoded):
        raise ValueError("A worktree contém um caminho com caractere de controle.")
    return decoded


def _safe_tree(tree: Path) -> list[str]:
    pending = [tree]
    paths = []
    while pending:
        folder = pending.pop()
        for child in folder.iterdir():
            if child == tree / ".git":
                continue
            _checked_name(os.fsencode(child.name))
            if child.name.casefold() == ".git":
                raise ValueError(f"Metadados Git inesperados na worktree: {child.relative_to(tree)}.")
            mode = child.lstat().st_mode
            if not stat.S_ISDIR(mode):
                paths.append(child.relative_to(tree).as_posix())
            if stat.S_ISLNK(mode):
                dest = child.readlink()
                try:
                    resolved = child.resolve(strict=False)
                except (OSError, RuntimeError) as exc:
                    raise ValueError(f"Link simbólico inválido: {child.relative_to(tree)}.") from exc
                depth = len(folder.relative_to(tree).parts)
                escapes = False
                for part in dest.parts:
                    depth += -1 if part == ".." else 1
                    if depth < 0:
                        escapes = True
                        break
                if (
                    dest.is_absolute()
                    or escapes
                    or not resolved.is_relative_to(tree)
                    or any(part.casefold() == ".git" for part in dest.parts)
                    or any(part.casefold() == ".git" for part in resolved.relative_to(tree).parts)
                ):
                    raise ValueError(f"Link simbólico inseguro: {child.relative_to(tree)}.")
            elif stat.S_ISDIR(mode):
                pending.append(child)
            elif not stat.S_ISREG(mode):
                raise ValueError(f"Arquivo especial na worktree: {child.relative_to(tree)}.")
    return paths


def _copy_commit(repo: Path, bare: Path, commit: str) -> None:
    # A fronteira rasa conserva o commit exato sem copiar objetos dos pais.
    # Gitlinks identificam commits em outros repositórios e ficam fora do pack.
    root_tree = _git(repo, "rev-parse", "--verify", f"{commit}^{{tree}}").strip()
    objects = {commit.encode(), root_tree}
    paths = set()
    entries = _git(repo, "ls-tree", "-r", "-t", "-z", "--full-tree", commit)
    for entry in entries.split(b"\0")[:-1]:
        fields, _, raw_path = entry.partition(b"\t")
        _, kind, oid = fields.split(b" ")
        path = _checked_name(raw_path)
        if path in paths:
            raise ValueError("O commit base contém caminhos Git duplicados.")
        paths.add(path)
        if kind != b"commit":
            objects.add(oid)
    (bare / "shallow").write_text(f"{commit}\n", encoding="ascii")
    with tempfile.TemporaryFile(dir=bare.parent) as pack:
        _git(
            repo,
            "pack-objects",
            "--stdout",
            "--quiet",
            "--no-reuse-delta",
            input_data=b"\n".join(sorted(objects)) + b"\n",
            stdout=pack,
        )
        pack.seek(0)
        _git(bare, "index-pack", "--stdin", "--strict", git_dir=bare, stdin=pack)
    _git(bare, "update-ref", "refs/heads/base", commit, git_dir=bare)
    _git(bare, "symbolic-ref", "HEAD", "refs/heads/base", git_dir=bare)
    _git(bare, "fsck", "--full", "--no-reflogs", "--no-dangling", git_dir=bare)


def create(repo: Path, root: Path, ids: list[str], commit: str) -> None:
    """Copia HEAD para um repositório bare e prepara as worktrees do laboratório."""
    _validate_commit(commit)
    for task_id in ids:
        _task_id(task_id)
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("Informe identificadores de tarefa únicos para criar as worktrees.")
    repo = _source(repo)
    if _head(repo) != commit:
        raise ValueError("O HEAD da origem mudou antes da criação do laboratório.")
    try:
        root = _private_root(root)
        common = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").removesuffix(b"\n")
        if root.is_relative_to(repo) or root.is_relative_to(Path(os.fsdecode(common)).resolve()):
            raise ValueError("O laboratório precisa ficar fora do checkout e dos metadados Git da origem.")
        if any(root.iterdir()):
            raise ValueError("O diretório do laboratório precisa estar vazio.")
        bare, trees = root / "git", root / "trees"
        bare.mkdir(mode=0o700)
        trees.mkdir(mode=0o700)
        object_format = "sha1" if len(commit) == 40 else "sha256"
        _git(bare, "init", "--bare", "--template=", f"--object-format={object_format}", ".")
        _copy_commit(repo, bare, commit)
        records = {}
        for task_id in ids:
            tree = trees / task_id
            _git(bare, "worktree", "add", "--detach", "--quiet", os.fspath(tree), commit, git_dir=bare)
            _safe_tree(tree)
            records[task_id] = {
                "tree": _identity(tree),
                "admin": _identity(bare / "worktrees" / task_id),
            }
        manifest = {
            "commit": commit,
            "root": _identity(root),
            "bare": _identity(bare),
            "trees": _identity(trees),
            "config": _digest(bare / "config"),
            "tasks": records,
        }
        with (root / "worktrees.json").open("x", encoding="utf-8") as stream:
            json.dump(manifest, stream, sort_keys=True)
    except OSError as exc:
        raise ValueError(f"Não foi possível preparar o laboratório Git: {exc}.") from exc


def _verified_tree(root: Path, task_id: str, commit: str) -> tuple[Path, Path, list[str]]:
    bare, trees = root / "git", root / "trees"
    try:
        manifest = json.loads(_regular(root / "worktrees.json"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("O manifesto de worktrees está inválido.") from exc
    if (
        manifest["commit"] != commit
        or manifest["root"] != _identity(root)
        or manifest["bare"] != _identity(bare)
        or manifest["trees"] != _identity(trees)
        or manifest["config"] != _digest(bare / "config")
        or _regular(bare / "shallow") != commit.encode() + b"\n"
    ):
        raise ValueError("A base, a configuração ou a estrutura do laboratório Git foi alterada.")
    tree = trees / task_id
    _identity(bare / "worktrees")
    admin = bare / "worktrees" / task_id
    record = manifest["tasks"][task_id]
    if _identity(tree) != record["tree"] or _identity(admin) != record["admin"]:
        raise ValueError(f"A worktree ou seu registro Git foi substituído: {task_id}.")
    if (
        _regular(tree / ".git") != b"gitdir: " + os.fsencode(admin) + b"\n"
        or _regular(admin / "gitdir") != os.fsencode(tree / ".git") + b"\n"
        or _regular(admin / "commondir") != b"../..\n"
        or _regular(admin / "HEAD") != commit.encode() + b"\n"
    ):
        raise ValueError(f"A worktree {task_id} tem metadados Git indevidos ou HEAD diferente da base.")
    for folder in (bare / "objects", bare / "objects" / "info", bare / "objects" / "pack"):
        _identity(folder)
    if os.path.lexists(bare / "objects" / "info" / "alternates"):
        raise ValueError("O repositório do laboratório passou a referenciar objetos Git externos.")
    return tree, admin, _safe_tree(tree)


def _verify_index(tree: Path, admin: Path, commit: str) -> tuple[set[str], str]:
    if os.path.lexists(admin / "index.lock") or any(admin.glob("sharedindex.*")):
        raise ValueError("O índice Git da worktree está bloqueado ou usa índice compartilhado.")
    index = _regular(admin / "index")
    hash_algorithm = hashlib.sha1 if len(commit) == 40 else hashlib.sha256
    digest_size = len(commit) // 2
    if len(index) < 12 + digest_size or hash_algorithm(index[:-digest_size]).digest() != index[-digest_size:]:
        raise ValueError("A verificação de integridade do índice Git falhou.")
    entries = _git(tree, "ls-files", "--stage", "-v", "-z", git_dir=admin, worktree=tree)
    paths = set()
    gitlinks = set()
    blobs = set()
    for entry in entries.split(b"\0")[:-1]:
        fields, sep, name = entry.partition(b"\t")
        flag, mode, oid, stage = fields.split(b" ")
        if flag != b"H" or stage != b"0" or not sep or not name:
            raise ValueError("O índice Git contém conflitos ou entradas ignoradas pela comparação.")
        path = _checked_name(name)
        if path in paths:
            raise ValueError("O índice Git contém caminhos duplicados.")
        paths.add(path)
        if mode in (b"100644", b"100755", b"120000"):
            blobs.add(oid)
        elif mode == b"160000":
            gitlinks.add(path)
        else:
            raise ValueError("O índice Git contém um tipo de arquivo inválido.")
    if blobs:
        requested = sorted(blobs)
        objects = _git(
            tree,
            "cat-file",
            "--batch-check=%(objectname) %(objecttype)",
            git_dir=admin,
            worktree=tree,
            input_data=b"\n".join(requested) + b"\n",
        )
        if objects.splitlines() != [oid + b" blob" for oid in requested]:
            raise ValueError("O índice Git referencia arquivos com objetos ausentes ou inválidos.")
    # A lista do índice é estável quando o Git só atualiza seu cache de stat.
    return gitlinks, hashlib.sha256(entries).hexdigest()


def inspect(root: Path, task_id: str, commit: str) -> list[str]:
    """Lista caminhos alterados no índice ou na worktree, inclusive os ignorados pelo Git."""
    return inspect_revision(root, task_id, commit)[0]


def inspect_revision(root: Path, task_id: str, commit: str) -> tuple[list[str], str]:
    """Confere a worktree e devolve também a identidade do conteúdo preparado no índice."""
    _task_id(task_id)
    _validate_commit(commit)
    try:
        root = _private_root(root)
        tree, admin, local_paths = _verified_tree(root, task_id, commit)
        gitlinks, staged = _verify_index(tree, admin, commit)
        paths = {
            path
            for path in local_paths
            if any(parent.as_posix() in gitlinks for parent in Path(path).parents)
        }
        # O status compara conteúdo quando os metadados divergem do índice.
        # A listagem separada inclui arquivos que seriam excluídos pelo ignore.
        status = _git(
            tree,
            "status",
            "--porcelain=v1",
            "-z",
            "--no-renames",
            "--untracked-files=no",
            "--ignore-submodules=none",
            git_dir=admin,
            worktree=tree,
        )
        paths.update(_checked_name(entry[3:]) for entry in status.split(b"\0") if entry)
        untracked = _git(tree, "ls-files", "--others", "-z", "--", git_dir=admin, worktree=tree)
        paths.update(_checked_name(path) for path in untracked.split(b"\0") if path)
        return sorted(paths), staged
    except (OSError, KeyError, TypeError, RuntimeError) as exc:
        raise ValueError(f"Não foi possível validar a worktree {task_id}: {exc}.") from exc
