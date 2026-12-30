"""Diagnóstico local de consumo e importação explícita de contadores de sessão."""

import json
import os
import re
import stat
from collections import Counter
from pathlib import Path

from . import costs, usage
from .telemetry import _MAX_COUNT, validate_usage
from .workspace import _unique, project_id, read_json

_MAX_SESSION = 128 * 1024 * 1024
_MAX_SESSION_LINE = 8 * 1024 * 1024
_SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def add_parser(actions, command):
    parser = command(actions, "optimize", "Diagnosticar o consumo de uma execução por papel")
    parser.add_argument("--state", required=True, type=Path, help="estado da execução")
    overhead = parser.add_mutually_exclusive_group()
    overhead.add_argument("--overhead", type=Path, help="contadores externos do coordenador")
    overhead.add_argument("--overhead-session", type=Path, help="JSONL de uma sessão dedicada do coordenador")
    parser.add_argument("--overhead-id", help="UUID da sessão exclusiva indicada em --overhead-session")


def _cache(rows):
    paired = [row for row in rows if all(row[field] is not None for field in usage._FIELDS[:2])]
    total = sum(row["input_tokens"] for row in paired)
    cached = sum(row["cached_input_tokens"] for row in paired)
    return {
        "measured_attempts": len(paired),
        "input_tokens": total if paired else None,
        "cached_input_tokens": cached if paired else None,
        "uncached_input_tokens": total - cached if paired else None,
        "percent": round(100 * cached / total, 2) if total else None,
    }


def _context(rows):
    measured = [row["context_bytes"] for row in rows if row["context_bytes"] is not None]
    audits = [row["optimization"] for row in rows if "optimization" in row]
    savings = [
        audit["full_bytes"] - audit["focused_bytes"]
        for audit in audits
        if audit["selection"] == "focused"
        and audit["full_bytes"] is not None
        and audit["focused_bytes"] is not None
        and audit["full_bytes"] > audit["focused_bytes"]
    ]
    return {
        "measured_attempts": len(measured),
        "observed_context_bytes": sum(measured) if measured else None,
        "max_context_bytes": max(measured, default=None),
        "audited_attempts": len(audits),
        "selections": dict(Counter(audit["selection"] for audit in audits)),
        "observed_focused_savings_bytes": sum(savings) if savings else None,
    }


def _profile(rows):
    return {**costs._subtotal(rows, None), "cache": _cache(rows), "context": _context(rows)}


def _component_measurements(total, coordinator):
    """Retorna valores observados e completos para os totais ponta a ponta."""
    agent_rows = total["attempts"]
    if agent_rows:
        agents = {
            "input_tokens": (total["observed"]["input_tokens"], total["totals"]["input_tokens"] is not None),
            "cached_input_tokens": (
                total["cache"]["cached_input_tokens"],
                total["cache"]["measured_attempts"] == agent_rows,
            ),
            "uncached_input_tokens": (
                total["cache"]["uncached_input_tokens"],
                total["cache"]["measured_attempts"] == agent_rows,
            ),
            "output_tokens": (
                total["observed"]["output_tokens"],
                total["totals"]["output_tokens"] is not None,
            ),
            "total_tokens": (total["observed_tokens"], total["totals"]["total_tokens"] is not None),
        }
    else:
        agents = {
            field: (0, True)
            for field in (
                "input_tokens",
                "cached_input_tokens",
                "uncached_input_tokens",
                "output_tokens",
                "total_tokens",
            )
        }

    counts = coordinator["usage"] if coordinator is not None else {}
    input_known = "input_tokens" in counts
    cached_known = "cached_input_tokens" in counts
    output_known = "output_tokens" in counts
    coordinator_tokens_known = input_known and output_known
    coordinator_values = {
        "input_tokens": (counts.get("input_tokens"), input_known),
        "cached_input_tokens": (counts.get("cached_input_tokens"), cached_known),
        "uncached_input_tokens": (
            counts["input_tokens"] - counts["cached_input_tokens"] if input_known and cached_known else None,
            input_known and cached_known,
        ),
        "output_tokens": (counts.get("output_tokens"), output_known),
        "total_tokens": (
            counts["input_tokens"] + counts["output_tokens"] if coordinator_tokens_known else None,
            coordinator_tokens_known,
        ),
    }

    totals = {}
    observed = {}
    for field in agents:
        agent_value, agent_known = agents[field]
        coordinator_value, coordinator_known = coordinator_values[field]
        present = [value for value in (agent_value, coordinator_value) if value is not None]
        observed[field] = sum(present) if present else None
        totals[field] = agent_value + coordinator_value if agent_known and coordinator_known else None
    return agents, coordinator_values, totals, observed


def _end_to_end(total, groups, coordinator):
    agents, coordinator_values, totals, observed = _component_measurements(total, coordinator)
    coordinator_measured = coordinator_values["total_tokens"][1]
    attempts = total["attempts"] + 1  # Uma medição agregada da coordenação também pode estar ausente.
    measured_attempts = total["measured_attempts"] + int(coordinator_measured)
    origins = set(total["origins"])
    if coordinator is not None:
        origins.add(coordinator["origin"])
    coverage = "unavailable"
    if origins:
        coverage = "complete" if measured_attempts == attempts else "partial"

    denominator = totals["total_tokens"]
    participation = {"agents_percent": None, "coordinator_percent": None, "roles": []}
    if denominator:
        participation["agents_percent"] = round(100 * agents["total_tokens"][0] / denominator, 2)
        coordinator_tokens = coordinator_values["total_tokens"][0]
        participation["coordinator_percent"] = round(100 * coordinator_tokens / denominator, 2)
        for role, rows in sorted(groups.items(), key=lambda item: (item[0] is None, item[0])):
            profile = _profile(rows)
            participation["roles"].append(
                {
                    "role": role,
                    "observed_tokens": profile["observed_tokens"],
                    "percent": round(100 * profile["observed_tokens"] / denominator, 2),
                }
            )
    else:
        participation["roles"] = []
        for role, rows in sorted(groups.items(), key=lambda item: (item[0] is None, item[0])):
            profile = _profile(rows)
            participation["roles"].append(
                {
                    "role": role,
                    "observed_tokens": profile["observed_tokens"],
                    "percent": None,
                }
            )

    return {
        "attempts": attempts,
        "measured_attempts": measured_attempts,
        "unmeasured_attempts": attempts - measured_attempts,
        "coverage": coverage,
        "origins": sorted(origins),
        "observed_tokens": observed["total_tokens"],
        "totals": totals,
        "observed": observed,
        "participation": participation,
    }


def _recommendations(total, rework, end_to_end=None):
    suggestions = []
    if total["unmeasured_attempts"]:
        suggestions.append("Registre entrada e saída de cada tentativa para comparar o consumo dos papéis.")
    cache = total["cache"]
    if cache["percent"] is not None and cache["percent"] < 50:
        suggestions.append("Compare o cache mantendo instruções comuns estáveis e dados da tarefa ao final.")
    context = total["context"]
    if context["measured_attempts"] > context["audited_attempts"]:
        suggestions.append(
            "Compare --auto-context em tarefas equivalentes, conferindo regras, critérios e evidências."
        )
    if rework["attempts"]:
        suggestions.append(
            "Confira o bloqueio e os critérios antes de repetir a etapa. "
            "Reaproveite evidências ainda válidas."
        )
    if end_to_end is not None:
        coordinator_share = end_to_end["participation"]["coordinator_percent"]
        if coordinator_share is not None and coordinator_share > 50:
            suggestions.append(
                f"A coordenação representa {coordinator_share:.2f}% dos tokens medidos. "
                "Concentre critérios, estado e decisões no pedido inicial e atualize o estado só nas transições de etapa."
            )
    return suggestions


def summary(state, repo, *, overhead=None, overhead_id=None):
    if state.get("type") != "bugnaldo-run-v1" or state.get("project") != project_id(repo):
        raise ValueError("Use um estado de execução deste checkout.")
    rows = costs._task_rows(state, None)
    total = _profile(rows)
    rework = _profile([row for row in rows if row["rework"]])
    groups = {}
    for row in rows:
        groups.setdefault(row["role"], []).append(row)
    roles = sorted(groups, key=lambda role: (role is None, role))
    if overhead is not None:
        counts = validate_usage(overhead)
        if not counts or counts != overhead or any(type(value) is not int for value in overhead.values()):
            raise ValueError("Informe apenas contadores de uso inteiros e consistentes do coordenador.")
        if overhead_id is not None:
            instances = {
                row.get("instance")
                for row in [*state["history"], *state["steps"].values()]
                if isinstance(row, dict) and isinstance(row.get("instance"), str)
            }
            if overhead_id in instances:
                raise ValueError("A sessão do coordenador deve ter ID diferente das instâncias dos agentes.")
        overhead = {
            "origin": "session-export" if overhead_id is not None else "client-reported",
            "usage": counts,
            **({"session_id": overhead_id} if overhead_id is not None else {}),
        }
    end_to_end = _end_to_end(total, groups, overhead)
    return {
        "agents": [{"role": role, **_profile(groups[role])} for role in roles],
        "total": total,
        "end_to_end": end_to_end,
        "rework": rework,
        "coordinator_overhead": overhead,
        "recommendations": _recommendations(total, rework, end_to_end),
    }


def run(a, repo, home):
    state = read_json(usage.input_path(a.state, repo, home))
    overhead_path = getattr(a, "overhead", None)
    session_path = getattr(a, "overhead_session", None)
    session_id = getattr(a, "overhead_id", None)
    if overhead_path is not None and session_path is not None:
        raise ValueError("Use --overhead ou --overhead-session, não os dois.")
    if (session_path is None) != (session_id is None):
        raise ValueError("Informe --overhead-session e --overhead-id juntos.")
    if session_path is not None:
        counts = session_usage(usage.input_path(session_path, repo, home), session_id)
        return summary(state, repo, overhead=counts, overhead_id=session_id)
    overhead = usage.reported(overhead_path, repo, home) if overhead_path else None
    return summary(state, repo, overhead=overhead)


def human(data):
    costs._print_subtotal("Execução", data["total"])
    costs._print_subtotal("Tentativas adicionais", data["rework"])
    for agent in data["agents"]:
        costs._print_subtotal(f"Papel {agent['role'] or 'desconhecido'}", agent)
        cache = agent["cache"]
        coverage = f"{cache['measured_attempts']}/{agent['attempts']} tentativas"
        percent = "indisponível" if cache["percent"] is None else f"{cache['percent']:.2f}%"
        print(f"  Cache · {percent} · {coverage} · tentativas adicionais {agent['retries']}")
        context = agent["context"]
        peak = costs._show(context["max_context_bytes"])
        savings = costs._show(context["observed_focused_savings_bytes"])
        print(f"  Maior contexto · {peak} bytes · redução focada observada · {savings} bytes")
    if overhead := data["coordinator_overhead"]:
        print("Coordenador · " + " · ".join(f"{name} {count}" for name, count in overhead["usage"].items()))
    end_to_end = data["end_to_end"]
    coverage = {"complete": "completa", "partial": "parcial", "unavailable": "indisponível"}[
        end_to_end["coverage"]
    ]
    print(
        f"Ponta a ponta · cobertura {coverage} · "
        f"{end_to_end['measured_attempts']}/{end_to_end['attempts']} tentativas de agentes e coordenação medidas"
    )
    for field, label in (
        ("uncached_input_tokens", "Entrada sem cache"),
        ("cached_input_tokens", "Entrada em cache"),
        ("output_tokens", "Saída"),
    ):
        value = end_to_end["totals"][field]
        if value is None:
            value = end_to_end["observed"][field]
            shown = "indisponível" if value is None else f"{value} observado"
        else:
            shown = str(value)
        print(f"  {label} · {shown} tokens")
    participation = end_to_end["participation"]
    coordinator_share = participation["coordinator_percent"]
    agents_share = participation["agents_percent"]

    def show_percent(value):
        return "indisponível" if value is None else f"{value:.2f}%"

    print(
        f"  Participação · coordenação {show_percent(coordinator_share)} · "
        f"agentes {show_percent(agents_share)}"
    )
    for role in participation["roles"]:
        print(f"    Papel {role['role'] or 'desconhecido'} · {show_percent(role['percent'])}")
    for suggestion in data["recommendations"]:
        print("  " + suggestion)


def _session_message(line):
    try:
        event = json.loads(line.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ValueError("Linha JSONL da sessão inválida.") from None
    if not isinstance(event, dict) or not isinstance(event.get("type"), str):
        raise ValueError("Evento JSONL da sessão inválido.")
    return event


def _counts_from_event(payload):
    info = payload.get("info")
    if info is None:
        return None
    raw = info.get("total_token_usage") if isinstance(info, dict) else None
    counts = validate_usage(raw)
    if not counts or not all(field in counts for field in ("input_tokens", "output_tokens")):
        raise ValueError("Contadores cumulativos da sessão inválidos.")
    if any(field in raw and field not in counts for field in usage._FIELDS):
        raise ValueError("Contadores cumulativos da sessão inválidos.")
    # O total sintético pode refletir a janela de contexto. Exportar apenas as parcelas de uso.
    if "total_tokens" in raw and (
        type(raw["total_tokens"]) is not int or not 0 <= raw["total_tokens"] <= _MAX_COUNT
    ):
        raise ValueError("Contadores cumulativos da sessão inválidos.")
    return counts


def _read_session(stream, expected_id):
    size = 0
    latest = None
    previous = {}
    identified = False
    while line := stream.readline(_MAX_SESSION_LINE + 1):
        size += len(line)
        if size > _MAX_SESSION or len(line) > _MAX_SESSION_LINE:
            raise ValueError("Arquivo de sessão acima do limite de 128 MiB ou linha acima de 8 MiB.")
        event = _session_message(line)
        event_type = event["type"]
        payload = event.get("payload")
        if not identified:
            if (
                event_type != "session_meta"
                or not isinstance(payload, dict)
                or not isinstance(payload.get("id"), str)
                or payload["id"] != expected_id
            ):
                raise ValueError("O ID informado deve corresponder aos metadados iniciais da sessão.")
            if payload.get("forked_from_id") is not None:
                raise ValueError("Use uma sessão individual sem histórico de outra sessão.")
            identified = True
            continue
        if event_type == "session_meta":
            raise ValueError("O arquivo possui mais de um registro de metadados de sessão.")
        if event_type != "event_msg" or not isinstance(payload, dict) or payload.get("type") != "token_count":
            continue
        if counts := _counts_from_event(payload):
            if any(count < previous.get(field, 0) for field, count in counts.items()):
                raise ValueError("Os contadores cumulativos da sessão diminuíram.")
            previous.update(counts)
            latest = counts
    if latest is None:
        raise ValueError("A sessão não contém contadores cumulativos válidos.")
    return latest


def session_usage(path, expected_id):
    """Lê um arquivo JSONL individual e retorna somente os contadores do último registro cumulativo."""
    if not isinstance(expected_id, str) or not _SESSION_ID.fullmatch(expected_id):
        raise ValueError("Confirme o ID UUID da sessão Codex em minúsculas.")
    path = Path(path).expanduser().absolute()
    if path.suffix != ".jsonl" or any(parent.is_symlink() for parent in path.parents):
        raise ValueError("Informe um arquivo de sessão JSONL regular, sem links.")
    try:
        entry = path.lstat()
        if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
            raise ValueError("Informe um arquivo de sessão JSONL regular, sem links.")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(before.st_mode)
                or before.st_nlink != 1
                or (entry.st_dev, entry.st_ino) != (before.st_dev, before.st_ino)
            ):
                raise ValueError("Informe um arquivo de sessão JSONL regular, sem links.")
            if before.st_size > _MAX_SESSION:
                raise ValueError("Arquivo de sessão acima do limite de 128 MiB.")
            counts = _read_session(stream, expected_id)
            after = os.fstat(stream.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("O arquivo de sessão mudou durante a leitura. Use uma cópia estável.")
    except OSError:
        raise ValueError("Não foi possível abrir o arquivo de sessão JSONL indicado.") from None
    return counts
