"""Evidências sintáticas e referências textuais em arquivos escolhidos."""

import ast
import re
from collections import Counter
from pathlib import Path

from . import planning
from .workspace import SECRET

_SECTIONS = ("definitions", "relationships", "references")
_MAX_FILES = 32
_MAX_FINDINGS = 40
_SUPPORTED = {
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".rb",
    ".php",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".cs",
    ".swift",
}
_CONFIG_NAME = re.compile(
    r"(?:^|[_.-])(?:conf|conftest|configs?|configurac(?:ao|oes)|configuration|env|setup|settings)(?:$|[_.-])"
)


def _config_path(parts: list[str]) -> bool:
    return any(_CONFIG_NAME.search(planning._normalized(part)) for part in parts)


def _code_parts(path: str) -> list[str]:
    parts = path.split("/")
    if (
        len(path) > 500
        or not path.isprintable()
        or ":" in path
        or "\\" in path
        or SECRET.search(path)
        or planning._SECRET.search(path)
        or _config_path(parts)
        or any(
            not part
            or part.startswith(".")
            or planning._SENSITIVE_PATH.search(part)
            or part.casefold() in planning._EXCLUDED_DIRECTORIES
            for part in parts
        )
        or Path(parts[-1]).suffix.casefold() not in _SUPPORTED
    ):
        raise ValueError("Arquivo fora do escopo de leitura.")
    return parts


def _expression_name(node: ast.AST) -> str | None:
    names = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return ".".join([node.id, *reversed(names)])
    return None


def _python_findings(source: str, query: str) -> dict[str, set[tuple[int, str]]]:
    tree = ast.parse(source)
    found: dict[str, set[tuple[int, str]]] = {key: set() for key in _SECTIONS}
    qualified = "." in query

    def matches(name: str | None) -> bool:
        return name is not None and (name if qualified else name.rsplit(".", 1)[-1]) == query

    nodes = [(tree, "")]
    while nodes:
        node, scope = nodes.pop()
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = ".".join(filter(None, (scope, node.name)))
            if matches(scope):
                kind = "classe" if isinstance(node, ast.ClassDef) else "função"
                found["definitions"].add((node.lineno, kind))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for entry in node.names:
                module = node.module if isinstance(node, ast.ImportFrom) else None
                written = ".".join(filter(None, (module, entry.name)))
                if matches(written) or matches(entry.asname):
                    found["relationships"].add((entry.lineno, "importação explícita"))
        elif isinstance(node, ast.Call):
            target = _expression_name(node.func)
            if matches(target):
                found["references"].add((node.lineno, "chamada sintática"))
        elif isinstance(node, (ast.Name, ast.Attribute)):
            name = _expression_name(node)
            if matches(name):
                found["references"].add((node.lineno, "uso sintático"))
        nodes.extend((child, scope) for child in ast.iter_child_nodes(node))

    calls = {line for line, kind in found["references"] if kind == "chamada sintática"}
    found["references"] = {
        (line, kind) for line, kind in found["references"] if kind != "uso sintático" or line not in calls
    }
    return found


def impact(repo: Path, files: list[Path], query: str, limit: int) -> dict:
    names = query.split(".")
    if not all(name.isidentifier() for name in names):
        raise ValueError("Informe um símbolo no formato nome ou módulo.nome.")
    if not 1 <= len(files) <= _MAX_FILES:
        raise ValueError("Indique de 1 a 32 arquivos com --file.")
    # Para chamadas pontuadas, a sequência textual deve começar em um nome independente.
    starting_boundary = r"(?<![\w.])" if len(names) > 1 else r"(?<!\w)"
    occurrence = re.compile(starting_boundary + re.escape(query) + r"(?!\w)")
    result = {
        **{key: [] for key in _SECTIONS},
        "reads": 0,
        "files_omitted": 0,
        "python_without_ast": 0,
        "findings_omitted": 0,
        "truncated": False,
    }
    if planning._bytes(result) > limit:
        raise ValueError("O limite não comporta os campos mínimos do impacto.")
    records = []
    counts: Counter[str] = Counter()
    for path in sorted({file.as_posix() for file in files}):
        try:
            parts = _code_parts(path)
            result["reads"] += 1
            source = planning._read_note(repo, parts)
            if SECRET.search(source):
                raise ValueError("Possível credencial.")
        except (OSError, ValueError):
            result["files_omitted"] += 1
            continue

        source = source.replace("\r\n", "\n").replace("\r", "\n")
        found = {key: set() for key in _SECTIONS}
        if Path(path).suffix.casefold() == ".py":
            try:
                found = _python_findings(source, query)
            except (SyntaxError, RecursionError, ValueError, OverflowError):
                result["python_without_ast"] += 1
        covered = {line for findings in found.values() for line, _ in findings}
        for line, content in enumerate(source.split("\n"), 1):
            if line not in covered and occurrence.search(content):
                found["references"].add((line, "pista textual"))
        for priority, field in enumerate(_SECTIONS):
            counts[field] += len(found[field])
            records.extend(
                (priority, path, line, kind) for line, kind in sorted(found[field])[:_MAX_FINDINGS]
            )

    result["findings_omitted"] = sum(counts.values())
    if planning._bytes(result) > limit:
        raise ValueError("O limite não comporta os contadores do impacto.")
    for priority, path, line, kind in sorted(records):
        if sum(len(result[field]) for field in _SECTIONS) >= _MAX_FINDINGS:
            break
        field = _SECTIONS[priority]
        result[field].append({"path": path, "line": line, "kind": kind})
        if planning._bytes(result) > limit:
            result[field].pop()
        else:
            result["findings_omitted"] -= 1
    result["truncated"] = bool(result["findings_omitted"])
    return result
