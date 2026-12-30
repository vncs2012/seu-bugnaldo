"""Identidade conservadora do checkout. Nunca roda comandos encontrados no projeto."""

import hashlib
import json
import os
import re
import stat
import subprocess
from pathlib import Path

from .workspace import clean

_SKIP = {".git", ".venv", "node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
_SENSITIVE = re.compile(
    r"(?:^|[-_.])(?:tokens?|passwords?|credentials?|secrets?|chaves?|id_rsa|id_ed25519|pem|key)(?:$|[-_.])",
    re.I,
)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def team_identity(team):
    """Memória e aprendizado acompanham os mesmos perfis ao trocar apenas modelos."""
    return digest({key: value for key, value in team.items() if key != "model_policy"})


def validate_scope(repo, scope):
    if not isinstance(scope, list) or len(scope) > 64:
        raise ValueError("Use até 64 caminhos de arquivo no escopo.")
    for name in scope:
        parts = clean(name).split("/")
        if (
            name != name.strip()
            or any(not p or p.startswith(".") or p in _SKIP or _SENSITIVE.search(p) for p in parts)
            or any(c in name for c in "\\:*?[]")
        ):
            raise ValueError("Use caminhos relativos de arquivos não sensíveis, sem links ou padrões.")
        target = repo / name
        if (
            target.resolve() != target
            or target.is_symlink()
            or (target.exists() and (not target.is_file() or target.stat().st_nlink != 1))
        ):
            raise ValueError("O escopo aceita somente arquivos individuais sem links.")
    return sorted(set(scope))


def _head(repo):
    if not (repo / ".git").exists():
        return None
    if (repo / ".git").is_symlink():
        raise ValueError("Marcador Git inválido para execução.")
    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "rev-parse", "--verify", "--quiet", "HEAD"],
            cwd=repo,
            env={
                "PATH": os.defpath,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_NO_LAZY_FETCH": "1",
                "GIT_TERMINAL_PROMPT": "0",
            },
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Não foi possível conferir a revisão Git.") from None
    if result.returncode == 1:
        return "unborn"
    if result.returncode or not re.fullmatch(rb"[0-9a-f]{40,64}\n?", result.stdout):
        raise ValueError("Confira a raiz Git antes de executar.")
    return result.stdout.decode().strip()


def _file_hash(path, info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 16 * 1024 * 1024:
        raise ValueError("O escopo aceita arquivos regulares de até 16 MiB, sem links.")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if os.fstat(stream.fileno()) != info:
            raise ValueError("O arquivo mudou durante a conferência.")
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(repo, scope):
    """Calcula hashes no escopo e verifica metadados no restante da árvore."""
    expected = set(validate_scope(repo, scope))
    head = _head(repo)
    outside = hashlib.sha256()
    scoped = {}
    count = 0

    def visit(root, depth):
        nonlocal count
        if depth > 64:
            raise ValueError("A árvore excede o limite de profundidade para execução.")
        with os.scandir(root) as entries:
            for item in sorted(entries, key=lambda e: e.name):
                count += 1
                if count > 50000:
                    raise ValueError("A árvore excede o limite de 50 mil entradas para execução.")
                info = item.stat(follow_symlinks=False)
                path = Path(item.path)
                if stat.S_ISDIR(info.st_mode):
                    if item.name not in _SKIP:
                        visit(path, depth + 1)
                    continue
                name = path.relative_to(repo).as_posix()
                if name in expected:
                    scoped[name] = (info.st_mode, _file_hash(path, info))
                else:
                    meta = (name, info.st_mode, info.st_size, info.st_ino, info.st_mtime_ns, info.st_ctime_ns)
                    outside.update(json.dumps(meta).encode())

    visit(repo, 0)
    rest = digest([head, outside.hexdigest()])
    return {"head": head, "outside": rest, "revision": digest([rest, scoped])}
