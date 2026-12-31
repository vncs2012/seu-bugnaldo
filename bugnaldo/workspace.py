"""Arquivos explícitos do usuário. A leitura do projeto não instala nada."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

LIMIT = 512 * 1024
SECRET = re.compile(
    r"(?i)(?:\b(?:[\w-]*[_-])?(?:api[ _-]?key|senha|passw(?:or)?d|token|secret|credencial|authorization)[\w-]*[\s\"']*[:=]"
    r"|\bbearer\s+\S+|\b(?:gh[pousr]_|github_pat_|\bsk-|AKIA|glpat-|xox[baprs]-)[\w-]{6,}"
    r"|-----BEGIN [^-]*PRIVATE KEY|://[^/\s]+:[^/\s]+@)"
)


def clean(value: object, limit: int = 500) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Informe um texto de 1 a {limit} caracteres.")
    if not value.isprintable() or SECRET.search(value):
        raise ValueError("Remova credenciais e caracteres de controle da entrada.")
    return value.strip()


def project_id(repo: Path) -> str:
    # Cada checkout recebe estado próprio, mesmo se compartilhar o histórico Git.
    return hashlib.sha256(os.fsencode(repo.resolve(strict=True))).hexdigest()[:12]


def external(path: Path, repo: Path) -> Path:
    """Nunca usar o checkout ou a instalação ativa como área de saída."""
    path = path.expanduser().absolute()
    if path.is_symlink() or any(a.is_symlink() for a in path.parents):
        raise ValueError("Escolha uma saída sem links simbólicos.")
    path = path.resolve()
    active = [Path.home() / ".codex", Path.home() / ".agents"]
    if os.environ.get("CODEX_HOME"):
        active.append(Path(os.environ["CODEX_HOME"]).expanduser())
    if any(path.is_relative_to(root.resolve()) for root in [repo, *active]):
        raise ValueError("Escolha uma saída fora do projeto e dos catálogos ativos.")
    return path


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Campo JSON duplicado.")
    return result


def read_json(path: Path) -> dict:
    path = path.expanduser()
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("Informe um arquivo JSON regular existente, sem link simbólico.")
    with path.open("rb") as f:
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("Arquivo de configuração maior que 512 KiB.")
    try:
        data = json.loads(raw.decode(), object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("JSON inválido, esperado objeto em UTF-8.") from None
    if not isinstance(data, dict):
        raise ValueError("O arquivo precisa conter um objeto JSON.")
    return data


def write_json(path: Path, data: dict, *, replace_draft: bool = False, compact: bool = False) -> None:
    layout = {"separators": (",", ":")} if compact else {"indent": 2}
    raw = (json.dumps(data, ensure_ascii=False, **layout) + "\n").encode()
    if len(raw) > LIMIT:
        raise ValueError("A configuração excede 512 KiB.")
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            if replace_draft:
                os.replace(tmp, path)
            else:
                # Criar sem substituir um arquivo já existente.
                os.link(tmp, path)
        except FileExistsError:
            raise ValueError("A saída já existe. Use outro nome ou retome o rascunho.") from None
        finally:
            tmp.unlink(missing_ok=True)
