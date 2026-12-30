"""Validação de lotes, conflitos de arquivos e disponibilidade de tarefas."""

import re
from graphlib import CycleError, TopologicalSorter
from itertools import combinations
from pathlib import Path

from .revision import validate_scope
from .workspace import clean

_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_REQUIRED = {"id", "task", "accept"}
_OPTIONAL = {"scope", "reads", "depends_on", "risk", "token_budget"}
_MAX_TASKS = 12


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Use IDs de até 32 caracteres com inicial minúscula, letras, dígitos, _ ou -.")
    return value


def _unique(values: list[str], field: str) -> list[str]:
    if len(set(values)) != len(values):
        raise ValueError(f"O campo {field} contém entradas duplicadas.")
    return values


def _paths(repo: Path, values: list, field: str) -> list[str]:
    try:
        normalized = validate_scope(repo, values)
    except (OSError, RuntimeError):
        raise ValueError(f"Não foi possível validar os caminhos de {field}.") from None
    if len(normalized) != len(values):
        raise ValueError(f"O campo {field} contém caminhos duplicados.")
    return normalized


def validate(repo: Path, manifest: dict) -> list[dict]:
    """Normaliza o manifesto e confere referências e ciclos antes do planejamento."""
    if not isinstance(manifest, dict) or manifest.keys() != {"tasks"}:
        raise ValueError("O manifesto deve conter o campo tasks.")
    entries = manifest["tasks"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= _MAX_TASKS:
        raise ValueError(f"Informe de 1 a {_MAX_TASKS} tarefas no lote.")

    repo = repo.resolve()
    tasks = []
    dependencies = {}
    for entry in entries:
        if not isinstance(entry, dict) or not _REQUIRED <= entry.keys() <= _REQUIRED | _OPTIONAL:
            raise ValueError(
                "Cada tarefa exige id, task e accept, com scope, reads, depends_on e risk opcionais."
            )
        task_id = _identifier(entry["id"])
        if task_id in dependencies:
            raise ValueError("O manifesto contém IDs de tarefa duplicados.")

        acceptance = entry["accept"]
        if not isinstance(acceptance, list) or not 1 <= len(acceptance) <= 64:
            raise ValueError("Informe de 1 a 64 critérios de aceitação por tarefa.")
        prerequisites = entry.get("depends_on", [])
        if not isinstance(prerequisites, list) or len(prerequisites) > _MAX_TASKS:
            raise ValueError(f"Informe até {_MAX_TASKS} IDs na lista depends_on.")
        prerequisites = _unique([_identifier(item) for item in prerequisites], "depends_on")
        risk = entry.get("risk", "auto")
        if risk not in ("auto", "low", "normal", "high"):
            raise ValueError("Use auto, low, normal ou high no campo risk.")

        tasks.append(
            {
                "id": task_id,
                "task": clean(entry["task"], 2000),
                "accept": _unique([clean(item) for item in acceptance], "accept"),
                "scope": _paths(repo, entry.get("scope", []), "scope"),
                "reads": _paths(repo, entry.get("reads", []), "reads"),
                "depends_on": prerequisites,
                "risk": risk,
            }
        )
        if "token_budget" in entry:
            from .policy import positive

            tasks[-1]["token_budget"] = positive(entry["token_budget"])
        dependencies[task_id] = prerequisites

    if any(dependency not in dependencies for pending in dependencies.values() for dependency in pending):
        raise ValueError("Todas as dependências precisam corresponder a tarefas do lote.")
    try:
        TopologicalSorter(dependencies).prepare()
    except CycleError:
        raise ValueError("As dependências do lote contêm um ciclo.") from None
    return tasks


def _overlap(first: set[str], second: set[str]) -> set[str]:
    """Retorna nomes iguais e nomes ancestrais delimitados por barras."""
    shared = first & second
    for descendants, ancestors in ((first, second), (second, first)):
        for name in descendants:
            parent = name.rpartition("/")[0]
            while parent:
                if parent in ancestors:
                    shared.update((name, parent))
                parent = parent.rpartition("/")[0]
    return shared


def analyze(tasks: list[dict], changed: dict[str, list[str]] | None = None) -> list[dict]:
    """Detecta conflitos usando os escopos, as leituras explícitas e as alterações observadas."""
    changes = changed if changed is not None else {}
    conflicts = []
    writes = {}
    reads = {}
    for task in tasks:
        task_id = task["id"]
        scope = set(task["scope"])
        actual = set(changes.get(task_id, []))
        writes[task_id] = scope | actual
        reads[task_id] = set(task.get("reads", []))
        outside = actual - scope
        if outside:
            conflicts.append({"kind": "out_of_scope", "tasks": [task_id], "paths": sorted(outside)})

    for first, second in combinations(writes, 2):
        write_write = _overlap(writes[first], writes[second])
        write_read = _overlap(writes[first], reads[second]) | _overlap(writes[second], reads[first])
        for kind, paths in (("write_write", write_write), ("write_read", write_read)):
            if paths:
                conflicts.append({"kind": kind, "tasks": [first, second], "paths": sorted(paths)})
    return conflicts


def ready(tasks: list[dict], statuses: dict[str, str], conflicts: list[dict], parallel: int) -> list[str]:
    """Seleciona tarefas pendentes na ordem do manifesto, até o limite de vagas."""
    slots = parallel - sum(status == "running" for status in statuses.values())
    if slots <= 0:
        return []
    blocked = {task_id for conflict in conflicts for task_id in conflict["tasks"]}
    while True:
        dependents = {task["id"] for task in tasks if blocked.intersection(task.get("depends_on", []))}
        if dependents <= blocked:
            break
        blocked.update(dependents)
    return [
        task["id"]
        for task in tasks
        if statuses.get(task["id"]) == "pending"
        and task["id"] not in blocked
        and all(statuses.get(dependency) == "reported" for dependency in task.get("depends_on", []))
    ][:slots]
