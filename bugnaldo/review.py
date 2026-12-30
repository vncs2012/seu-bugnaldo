"""Revisão local e limitada de alterações entre dois estados de um arquivo."""

import re
import warnings
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import PurePosixPath

from .planning import _SECRET
from .workspace import SECRET

_MAX_FILES = 768
_MAX_FILE_BYTES = 256 * 1024
_MAX_TOTAL_BYTES = 16 * 1024 * 1024
_MAX_LINES = 12_000
_MAX_LINE_CHARS = 4_096
_MAX_DIFF_WORK = 1_000_000
_MAX_TOTAL_DIFF_WORK = 8_000_000
_MAX_SCAN_WORK = 16_000_000
_MAX_FINDINGS = 100

_FIELDS = {"task", "path", "before", "after", "before_mode", "after_mode"}
_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_BINARY = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]")
_MARKER = re.compile(r"^[ \t]*(?:<{7,}|\|{7,}|>{7,})(?:[ \t]|$)|^[ \t]*={7,}[ \t]*$")
_TEST_DISABLED = re.compile(
    r"^[ \t]*(?:@(?:(?:unittest|pytest\.mark)\.)?skip(?:If|Unless|if)?\b"
    r"|(?:self\.skipTest|pytest\.skip|(?:it|test|describe)\.skip)\s*\()"
)
_MESSAGES = {
    "analysis-limit": ("blocker", "A revisão excedeu o limite de análise automática do arquivo."),
    "binary-content": ("blocker", "A revisão requer texto UTF-8 sem caracteres de controle binários."),
    "conflict-marker": ("blocker", "A linha adicionada parece conter um marcador de conflito."),
    "possible-credential": ("blocker", "A linha adicionada parece conter uma credencial."),
    "python-syntax": ("blocker", "O arquivo Python passou a apresentar um erro de sintaxe."),
    "file-deleted": ("warning", "O diff remove o arquivo."),
    "executable-added": ("warning", "O diff acrescenta permissão de execução ao arquivo."),
    "mode-changed": ("warning", "O diff altera as permissões do arquivo."),
    "test-disabled": ("warning", "O diff acrescenta uma diretiva que pode pular testes."),
    "trailing-whitespace": ("warning", "A linha adicionada termina com espaço ou tabulação."),
}


class _LimitExceeded(Exception):
    pass


@dataclass
class _Budget:
    remaining_bytes: int = _MAX_TOTAL_BYTES
    diff_work: int = _MAX_TOTAL_DIFF_WORK
    scan_work: int = _MAX_SCAN_WORK


def _secret(value: str) -> bool:
    return bool(SECRET.search(value) or _SECRET.search(value))


def _validate(change: dict) -> tuple[str, str]:
    message = "Informe alterações com tarefa, caminho, conteúdo em bytes e permissões válidas."
    if not isinstance(change, dict) or change.keys() != _FIELDS:
        raise ValueError(message)
    task, path = change["task"], change["path"]
    if not isinstance(task, str) or not _ID.fullmatch(task) or _secret(task):
        raise ValueError(message)
    if (
        not isinstance(path, str)
        or not 1 <= len(path) <= 500
        or not path.isprintable()
        or any(part in {"", ".", ".."} for part in path.split("/"))
        or "\\" in path
        or _secret(path)
    ):
        raise ValueError(message)
    for data, mode in ((change["before"], change["before_mode"]), (change["after"], change["after_mode"])):
        if data is None and mode is None:
            continue
        if not isinstance(data, bytes) or type(mode) is not int or not 0 <= mode <= 0o7777:
            raise ValueError(message)
    return task, path


def _lines(source: str) -> list[str]:
    lines = source.splitlines(keepends=True)
    if len(lines) > _MAX_LINES or any(len(line) > _MAX_LINE_CHARS for line in lines):
        raise _LimitExceeded
    return lines


def _diff(before: list[str], after: list[str], budget: _Budget) -> tuple[list[str], list[tuple[int, str]]]:
    """Isola a região alterada antes de calcular as remoções e adições."""
    start = 0
    before_end, after_end = len(before), len(after)
    while start < min(before_end, after_end) and before[start] == after[start]:
        start += 1
    while start < min(before_end, after_end) and before[before_end - 1] == after[after_end - 1]:
        before_end -= 1
        after_end -= 1

    work = (before_end - start) * (after_end - start)
    if work > min(_MAX_DIFF_WORK, budget.diff_work):
        raise _LimitExceeded
    budget.diff_work -= work
    matcher = SequenceMatcher(None, before[start:before_end], after[start:after_end], autojunk=False)
    removed = []
    added = []
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            continue
        removed.extend(before[start + old_start : start + old_end])
        added.extend(enumerate(after[start + new_start : start + new_end], start=start + new_start + 1))
    return removed, added


def _python_error(source: bytes) -> tuple[int | None, str, str] | None:
    # O compilador valida também construções que ast.parse aceita fora do contexto.
    # Suprime SyntaxWarning porque o diagnóstico padrão pode imprimir texto do projeto.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(source, "<revisão>", "exec", dont_inherit=True)
    except SyntaxError as exc:
        return exc.lineno or None, exc.msg, (exc.text or "").strip()
    except (OverflowError, RecursionError):
        raise _LimitExceeded from None
    return None


def _line_findings(path: str, removed: list[str], added: list[tuple[int, str]]):
    candidate = PurePosixPath(path.lower())
    is_test = (
        {"test", "tests", "__tests__"}.intersection(candidate.parts[:-1])
        or candidate.name.startswith("test_")
        or candidate.stem.endswith(("_test", ".test", ".spec"))
    )
    old_lines = Counter(line.rstrip(" \t\r\n") for line in removed)
    old_whitespace = Counter(line.rstrip("\r\n") for line in removed)
    for number, line in added:
        content = line.rstrip("\r\n")
        stripped = content.rstrip(" \t")
        if old_whitespace[content]:
            old_whitespace[content] -= 1
        elif content != stripped:
            yield "trailing-whitespace", number
        if old_lines[stripped]:
            old_lines[stripped] -= 1
            continue
        if number == 1:
            stripped = stripped.removeprefix("\ufeff")
        if _MARKER.search(stripped):
            yield "conflict-marker", number
        if _secret(stripped):
            yield "possible-credential", number
        if is_test and _TEST_DISABLED.search(stripped):
            yield "test-disabled", number


def _review_file(file: dict, before: bytes, after: bytes, budget: _Budget):
    if max(len(before), len(after)) > _MAX_FILE_BYTES or len(before) + len(after) > budget.remaining_bytes:
        raise _LimitExceeded
    budget.remaining_bytes -= len(before) + len(after)
    old, new = before.decode("utf-8"), after.decode("utf-8")
    if _BINARY.search(old) or _BINARY.search(new):
        raise UnicodeError

    removed, added = _diff(_lines(old), _lines(new), budget)
    scan_work = sum(len(line) ** 2 for _, line in added)
    if scan_work > budget.scan_work:
        raise _LimitExceeded
    budget.scan_work -= scan_work

    path = file["path"]
    syntax = None
    if added or removed:
        if file["kind"] != "deleted" and PurePosixPath(path).suffix.lower() in {".py", ".pyi"}:
            error = _python_error(after)
            if error is not None:
                previous_error = _python_error(before)
                if previous_error is None or previous_error[1:] != error[1:]:
                    syntax = ("python-syntax", error[0])

    file["added"], file["removed"] = len(added), len(removed)
    if syntax is not None:
        yield syntax
    yield from _line_findings(path, removed, added)


def analyze(changes: list[dict]) -> dict:
    """Resume os diffs sem acesso ao projeto, ao Git ou ao texto nos resultados."""
    if not isinstance(changes, list) or len(changes) > _MAX_FILES:
        raise ValueError("Informe uma lista de até 768 alterações para revisão.")
    indexed = {}
    for change in changes:
        key = _validate(change)
        if key in indexed:
            raise ValueError("Informe uma única alteração por caminho de cada tarefa.")
        indexed[key] = change

    findings = {"blocker": [], "warning": []}
    blocked_tasks = set()
    count = 0
    files = []
    budget = _Budget()

    def report(task, path, code, line=None):
        nonlocal count
        severity, message = _MESSAGES[code]
        if severity == "blocker":
            blocked_tasks.add(task)
        count += 1
        if len(findings[severity]) < _MAX_FINDINGS:
            findings[severity].append(
                {
                    "task": task,
                    "path": path,
                    "line": line,
                    "severity": severity,
                    "code": code,
                    "message": message,
                }
            )

    for (task, path), change in sorted(indexed.items()):
        before, after = change["before"], change["after"]
        before_mode, after_mode = change["before_mode"], change["after_mode"]
        if before == after and before_mode == after_mode:
            continue
        if before is None:
            kind = "added"
        elif after is None:
            kind = "deleted"
            report(task, path, "file-deleted")
        elif before == after:
            kind = "mode-only"
        else:
            kind = "modified"

        if (after_mode or 0) & 0o111 and not (before_mode or 0) & 0o111:
            report(task, path, "executable-added")
        elif before_mode is not None and after_mode is not None and before_mode != after_mode:
            report(task, path, "mode-changed")

        file = {
            "task": task,
            "path": path,
            "kind": kind,
            "added": None,
            "removed": None,
            "before_mode": before_mode,
            "after_mode": after_mode,
        }
        files.append(file)
        try:
            for code, line in _review_file(file, before or b"", after or b"", budget):
                report(task, path, code, line)
        except UnicodeError:
            report(task, path, "binary-content")
        except _LimitExceeded:
            report(task, path, "analysis-limit")

    shown = (findings["blocker"] + findings["warning"])[:_MAX_FINDINGS]
    return {
        "files": files,
        "findings": shown,
        "blocked": bool(blocked_tasks),
        "blocked_tasks": sorted(blocked_tasks),
        "omitted": count - len(shown),
    }
