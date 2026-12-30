"""Coleta curta e autorizada de arquivos e diferenças locais de um commit.

``collect`` returns ``{"files": [...], "truncated": bool}``. Without a base,
items follow :func:`evidence._file` and contain the explicitly requested file
contents. With a full local commit SHA, unchanged paths are omitted and each
changed regular file has a unified ``diff`` plus an ``added``, ``removed`` or
``modified`` status. Errors are returned without exposing file data. Both
forms cap aggregate displayed file data at 8 KiB.
"""

import difflib
import os
import re
import stat
import subprocess
from contextlib import ExitStack
from pathlib import Path

from . import evidence
from .revision import validate_scope
from .workspace import SECRET

_MAX_FILES = 16
_FILE_SCAN = 128 * 1024
_TOTAL_LIMIT = 8 * 1024
_GIT_TIMEOUT = 5
_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_GIT_ENV = {
    "PATH": os.defpath,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "LC_ALL": "C",
}


def _git(repo, args, limit=4096):
    """Run a fixed Git plumbing command without a shell and with bounded output."""
    argv = [
        "git",
        "--no-pager",
        "--no-optional-locks",
        "--no-replace-objects",
        "-c",
        "core.fsmonitor=false",
        *args,
    ]
    return evidence._capture(argv, repo, _GIT_ENV, _GIT_TIMEOUT, limit=limit)


def _base_blob(repo, commit, name):
    """Return validated UTF-8 bytes from one regular file in a commit, or None."""
    code, tree, truncated = _git(repo, ["ls-tree", "-z", "--full-tree", commit, "--", name], limit=8192)
    if code or truncated:
        raise ValueError("Não foi possível consultar o caminho no commit local.")
    entries = [entry for entry in tree.split(b"\0") if entry]
    if not entries:
        return None
    if len(entries) != 1 or b"\t" not in entries[0]:
        raise ValueError("O commit não contém um arquivo regular nesse caminho.")
    header, path = entries[0].split(b"\t", 1)
    fields = header.split()
    if path != os.fsencode(name) or len(fields) != 3:
        raise ValueError("O commit não contém um arquivo regular nesse caminho.")
    mode, kind, object_id = fields
    if mode not in (b"100644", b"100755") or kind != b"blob":
        raise ValueError("O lado anterior precisa ser um arquivo regular sem link.")
    if not re.fullmatch(rb"[0-9a-f]{40,64}", object_id):
        raise ValueError("O objeto do arquivo no commit é inválido.")
    code, raw, truncated = _git(repo, ["cat-file", "blob", object_id.decode("ascii")], limit=_FILE_SCAN + 1)
    if code or truncated or len(raw) > _FILE_SCAN:
        raise ValueError("Arquivo anterior ausente, inválido ou acima de 128 KiB.")
    _validate_content(raw)
    return raw


def _validate_content(raw):
    if len(raw) > _FILE_SCAN:
        raise ValueError("Arquivo acima de 128 KiB.")
    content = raw.decode("utf-8")
    if "\0" in content:
        raise ValueError("Arquivo binário.")
    if SECRET.search(content):
        raise ValueError("Arquivo com possível credencial.")
    return content


def _working_file(repo, name):
    """Read a working-tree file with evidence's regular-file and race checks."""
    try:
        validate_scope(repo, [name])
    except (TypeError, ValueError):
        raise ValueError("Caminho sensível ou inválido, ou arquivo com link.") from None

    flags = os.O_RDONLY | os.O_NOFOLLOW
    try:
        with ExitStack() as stack:
            directory = os.open(repo, flags | os.O_DIRECTORY)
            stack.callback(os.close, directory)
            *parents, basename = Path(name).parts
            for part in parents:
                directory = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
                stack.callback(os.close, directory)
            try:
                fd = os.open(basename, flags | os.O_NONBLOCK, dir_fd=directory)
            except FileNotFoundError:
                return None
            with os.fdopen(fd, "rb") as stream:
                meta = os.fstat(stream.fileno())
                if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                    raise ValueError("A leitura aceita apenas arquivos regulares sem links.")
                raw = stream.read(_FILE_SCAN + 1)
                current = os.fstat(stream.fileno())
                if (current.st_size, current.st_mtime_ns, current.st_ctime_ns) != (
                    meta.st_size,
                    meta.st_mtime_ns,
                    meta.st_ctime_ns,
                ):
                    raise ValueError("O arquivo mudou durante a leitura.")
    except FileNotFoundError:
        # A directory component was removed from the working tree.
        return None
    except OSError:
        raise ValueError("Não foi possível ler o arquivo regular em UTF-8.") from None
    _validate_content(raw)
    return raw


def _error_item(name, message):
    return {"path": name if isinstance(name, str) else "", "error": message}


def _clip(raw, limit):
    """Clip bytes at a UTF-8 boundary, keeping the aggregate bound exact."""
    if len(raw) <= limit:
        return raw, False
    return raw[:limit].decode("utf-8", errors="ignore").encode("utf-8"), True


def _collect_files(repo, files):
    reports = []
    used = 0
    truncated = False
    for name in dict.fromkeys(files):
        report = evidence._file(repo, name)
        if "content" in report:
            data = report["content"].encode("utf-8")
            data, limited = _clip(data, max(0, _TOTAL_LIMIT - used))
            report["content"] = data.decode("utf-8")
            used += len(data)
            report["truncated"] = report["truncated"] or limited
        truncated |= report.get("truncated", False)
        reports.append(report)
    return {"files": reports, "truncated": truncated}


def _unified(name, before, after):
    before_text = "" if before is None else _validate_content(before)
    after_text = "" if after is None else _validate_content(after)
    status = "added" if before is None else "removed" if after is None else "modified"
    old_lines = [] if before is None else before_text.splitlines(keepends=True)
    new_lines = [] if after is None else after_text.splitlines(keepends=True)
    old_name = "/dev/null" if before is None else f"a/{name}"
    new_name = "/dev/null" if after is None else f"b/{name}"
    # Inserir o marcador depois da comparação preserva mudanças só na quebra final.
    lines = difflib.unified_diff(old_lines, new_lines, old_name, new_name, lineterm="\n")
    output = "".join(
        line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines
    )
    return status, output


def _limit_diff(output, limit):
    raw = output.encode("utf-8")
    if len(raw) <= limit:
        return output, False
    clipped = raw[:limit]
    newline = clipped.rfind(b"\n")
    if newline < 0:
        return "", True
    return clipped[: newline + 1].decode("utf-8", errors="ignore"), True


def _collect_delta(repo, files, commit):
    try:
        code, raw, truncated = _git(repo, ["cat-file", "-t", commit], limit=32)
    except subprocess.TimeoutExpired:
        return {
            "files": [],
            "truncated": False,
            "error": "O Git excedeu o prazo para consultar o commit local.",
        }
    except OSError:
        return {
            "files": [],
            "truncated": False,
            "error": "Não foi possível consultar o commit Git local.",
        }
    if code or truncated or raw != b"commit\n":
        return {
            "files": [],
            "truncated": False,
            "error": "Informe um SHA completo de commit Git local disponível.",
        }

    reports = []
    used = 0
    truncated_any = False
    for name in dict.fromkeys(files):
        try:
            validate_scope(repo, [name])
            before = _base_blob(repo, commit, name)
            after = _working_file(repo, name)
            if before == after:
                continue
            status, output = _unified(name, before, after)
            # Both full sides are checked before a single hunk can be exposed.
            if SECRET.search(output):
                raise ValueError("Arquivo com possível credencial.")
            output, limited = _limit_diff(output, max(0, _TOTAL_LIMIT - used))
            used += len(output.encode("utf-8"))
            reports.append({"path": name, "status": status, "diff": output, "truncated": limited})
            truncated_any |= limited
        except subprocess.TimeoutExpired:
            reports.append(_error_item(name, "O Git excedeu o prazo para ler o arquivo anterior."))
        except OSError:
            reports.append(_error_item(name, "Não foi possível ler o arquivo anterior no commit."))
        except (TypeError, ValueError) as error:
            reports.append(_error_item(name, str(error)))
    return {"files": reports, "truncated": truncated_any}


def collect(repo: Path, files: list[str], since: str | None) -> dict:
    """Collect explicitly named files, optionally as a safe local Git delta.

    ``since`` must be a complete 40- or 64-character commit SHA already
    available locally. The working tree is compared to that commit; the index
    is not used, and no checkout or network operation is performed. Invalid
    paths are reported per item. The file count and aggregate displayed data
    are capped; unavailable Git history is reported by a top-level ``error``.
    """
    if not isinstance(repo, Path):
        repo = Path(repo)
    if not isinstance(files, list) or len(files) > _MAX_FILES:
        return {
            "files": [],
            "truncated": False,
            "error": f"Use até {_MAX_FILES} arquivos explícitos.",
        }
    try:
        repo = repo.expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        return {"files": [], "truncated": False, "error": "Informe a raiz de um checkout Git."}
    if not repo.is_dir() or not (repo / ".git").exists() or (repo / ".git").is_symlink():
        return {"files": [], "truncated": False, "error": "Informe a raiz de um checkout Git."}
    if since is None:
        return _collect_files(repo, files)
    if not isinstance(since, str) or not _SHA.fullmatch(since):
        return {
            "files": [],
            "truncated": False,
            "error": "Informe um SHA completo de commit Git local disponível.",
        }
    return _collect_delta(repo, files, since)
