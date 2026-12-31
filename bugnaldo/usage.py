"""Contadores da execução e contagem de texto local, com origens distintas."""

import hashlib
import os
import re
import sys
import time
from decimal import Decimal, localcontext
from pathlib import Path

from . import forecast_progress
from .planning import _bytes
from .telemetry import validate_usage
from .workspace import clean, external, project_id, read_json

_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
_JSON_LIMIT = 1024 * 1024
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def add_parser(actions, command):
    p = command(actions, "usage", "Consultar consumo por tentativa ou contar um texto local")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--state", type=Path, help="estado da execução")
    mode.add_argument(
        "--count-stdin", action="store_true", help="contar texto UTF-8 via tiktoken (o200k_base)"
    )
    p.add_argument("--details", action="store_true", help="incluir métricas de cada tentativa")
    p.add_argument(
        "--rates",
        nargs=3,
        metavar=("ENTRADA", "CACHE", "SAIDA"),
        help="simular todas as tentativas com as mesmas tarifas por milhão",
    )


def reserved(packet):
    context = packet["context"]
    return {
        "role": packet["role"],
        "context_bytes": _bytes(context),
        "packet_bytes": _bytes(packet),
        "reads": context["reads"],
        "started_ms": time.time_ns() // 1_000_000,
    }


def finish(row, counts, *, internal):
    metrics = dict(row.get("metrics", {}))
    start = metrics.pop("started_ms", None)
    now = time.time_ns() // 1_000_000
    if type(start) is int and 0 < start <= now:
        metrics["elapsed_ms"] = now - start
    if actual := validate_usage(counts):
        metrics["usage"] = actual
        metrics["origin"] = "codex-exec" if internal else "client-reported"
    return metrics


def input_path(path, repo, home):
    path = external(path, repo)
    if path.is_relative_to(home.resolve()) or {".agents", ".git", ".codex", ".aws", ".ssh"}.intersection(
        path.parts
    ):
        raise ValueError("Escolha um arquivo fora do checkout e dos catálogos ativos.")
    return path


def reported(path, repo, home):
    """Importação deliberada de um objeto de contadores. Rejeita transcrições ou logs."""
    data = read_json(input_path(path, repo, home))
    counts = validate_usage(data)
    if not counts or counts != data or any(type(v) is not int for v in data.values()):
        raise ValueError("Informe somente os contadores de uso inteiros e consistentes desta tentativa.")
    return counts


def _row(key, entry, rates):
    if not isinstance(key, str) or not re.fullmatch(r"s[1-9][0-9]{0,3}", key):
        raise ValueError("Etapa de consumo inválida.")
    return {"step": key, **_attempt_row(entry, rates)}


def _attempt_row(entry, rates=None):
    if not isinstance(entry, dict) or entry.get("status") not in ("passed", "failed", "blocked", "running"):
        raise ValueError("Tentativa inválida.")
    info = entry.get("metrics", {})
    if not isinstance(info, dict):
        raise ValueError("Métricas inválidas.")
    counts = validate_usage(info.get("usage")) or {}
    if info.get("usage", {}) != counts or any(type(v) is not int for v in info.get("usage", {}).values()):
        raise ValueError("Contadores inválidos no estado.")
    origin = info.get("origin")
    if counts and origin not in ("codex-exec", "client-reported"):
        raise ValueError("Contadores sem origem conhecida.")
    role = info.get("role")
    if role is not None and (not isinstance(role, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", role)):
        raise ValueError("Papel inválido no estado.")
    row = {"role": role, "status": entry["status"], "origin": origin if counts else None}
    for name in ("context_bytes", "packet_bytes", "reads", "elapsed_ms"):
        value = info.get(name)
        row[name] = value if type(value) is int and value >= 0 else None
    if "optimization" in info:
        audit = info["optimization"]
        if (
            not isinstance(audit, dict)
            or audit.get("selection") not in ("full", "focused")
            or not isinstance(audit.get("reason"), str)
            or not re.fullmatch("[a-z_]{1,40}", audit["reason"])
            or any(
                value is not None and (type(value) is not int or value < 0)
                for value in (audit.get("full_bytes"), audit.get("focused_bytes"))
            )
        ):
            raise ValueError("Medição de contexto inválida.")
        row["optimization"] = {
            key: audit.get(key) for key in ("selection", "reason", "full_bytes", "focused_bytes")
        }
    row.update({f: counts.get(f) for f in _FIELDS})
    if "input_tokens" in counts and "output_tokens" in counts:
        row["total_tokens"] = counts["input_tokens"] + counts["output_tokens"]
    else:
        row["total_tokens"] = None
    for field in ("model", "actual_model"):
        if field in info:
            row[field] = _model_id(info[field])
    snapshot = None
    if "rates" in info:
        if not _has_model(row) or not isinstance(info["rates"], list) or not info["rates"]:
            raise ValueError("Tarifas inválidas no estado.")
        snapshot = _rates(info["rates"])
        row["rates"] = list(info["rates"])
    if _has_model(row):
        row["estimated_cost"] = _price(row, rates if rates is not None else snapshot)
    return row


def _model_id(value):
    if not isinstance(value, str) or not _MODEL.fullmatch(value):
        raise ValueError("Identificador de modelo inválido.")
    return clean(value, 128)


def _rates(rates):
    if not rates:
        return None
    if len(rates) != 3 or any(
        not isinstance(v, str) or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,10})?", v) for v in rates
    ):
        raise ValueError("Use três tarifas não negativas por milhão, com ponto decimal.")
    return tuple(map(Decimal, rates))


def _price(totals, rates):
    if rates is None or any(totals.get(f) is None for f in _FIELDS[:3]):
        return None
    with localcontext() as ctx:
        ctx.prec = 50
        inp, cache, out = rates
        value = (
            (totals["input_tokens"] - totals["cached_input_tokens"]) * inp
            + totals["cached_input_tokens"] * cache
            + totals["output_tokens"] * out
        ) / 1_000_000
        return format(value, "f")


def _pricing(rows, rates):
    if rates is None:
        values = [Decimal(cost) for row in rows if (cost := row.get("estimated_cost")) is not None]
        with localcontext() as ctx:
            ctx.prec = 50
            observed = format(sum(values), "f") if values else None
        priced = len(values)
    else:
        billable = _FIELDS[:3]
        measured = [row for row in rows if all(row[field] is not None for field in billable)]
        counts = {field: sum(row[field] for row in measured) for field in billable}
        observed = _price(counts, rates) if measured else None
        priced = len(measured)
    return {
        "priced_attempts": priced,
        "unpriced_attempts": len(rows) - priced,
        "estimated_cost": observed if priced == len(rows) else None,
        "observed_cost": observed,
    }


def _has_model(row):
    return "model" in row or "actual_model" in row


def _by_model(rows, summarize):
    groups = {}
    for row in rows:
        model = row.get("actual_model", row.get("model"))
        groups.setdefault(model, []).append(row)
    models = sorted(groups, key=lambda model: (model is None, model))
    return [{"model": model, **summarize(groups[model])} for model in models]


def _model_detail(row):
    parts = []
    for field, label in (("model", "modelo solicitado"), ("actual_model", "modelo informado")):
        if field in row:
            parts.append(f"{label} {row[field]}")
    if _has_model(row):
        parts.append(f"custo estimado {row['estimated_cost'] or 'indisponível'}")
    return "".join(f" · {part}" for part in parts)


def _rows(state, rates=None):
    history, steps = state.get("history"), state.get("steps")
    if not isinstance(history, list) or not isinstance(steps, dict) or not steps:
        raise ValueError("Estado de execução incompleto.")
    rows = []
    for prior in history:
        if not isinstance(prior, dict) or not isinstance(prior.get("id"), str) or prior["id"] not in steps:
            raise ValueError("Histórico inválido.")
        row = _row(prior["id"], prior, rates)
        if row["status"] == "running":
            row["status"] = "interrupted"
        rows.append(row)
    for key, entry in steps.items():
        if not isinstance(entry, dict):
            raise ValueError("Etapa inválida.")
        if entry.get("status") != "pending" and entry.get("channel") != "local-qa":
            rows.append(_row(key, entry, rates))
    return rows


def _subtotal(rows, rates):
    completed = [r for r in rows if r["total_tokens"] is not None]
    totals = {}
    for field in (*_FIELDS, "total_tokens", "context_bytes", "packet_bytes", "reads", "elapsed_ms"):
        totals[field] = (
            sum(r[field] for r in rows) if rows and all(r[field] is not None for r in rows) else None
        )
    return {
        "attempts": len(rows),
        "measured_attempts": len(completed),
        "unmeasured_attempts": len(rows) - len(completed),
        "coverage": (
            "complete"
            if completed and len(completed) == len(rows)
            else "partial"
            if any(r["origin"] is not None for r in rows)
            else "unavailable"
        ),
        "origins": sorted({r["origin"] for r in rows if r["origin"]}),
        "observed_tokens": sum(r["total_tokens"] for r in completed) if completed else None,
        "totals": totals,
        **_pricing(rows, rates),
    }


def summary(state, repo, *, details=False, rates=None):
    if state.get("type") != "bugnaldo-run-v1" or state.get("project") != project_id(repo):
        raise ValueError("Use um estado de execução deste checkout.")
    rates = _rates(rates)
    rows = _rows(state, rates)
    data = _subtotal(rows, rates)
    if local := [key for key, row in state["steps"].items() if row.get("channel") == "local-qa"]:
        data["local_qa"] = local
    data["retries"] = len(state["history"])
    data.update(forecast_progress.comparison(state, data["totals"]))
    if any(map(_has_model, rows)):
        data["by_model"] = _by_model(rows, lambda group: _subtotal(group, rates))
    elif data["observed_cost"] is None or data["estimated_cost"] is not None:
        data.pop("priced_attempts")
        data.pop("observed_cost")
    if details:
        data["details"] = rows
    return data


def _compact_subtotal(subtotal):
    fields = (
        "attempts",
        "measured_attempts",
        "unmeasured_attempts",
        "coverage",
        "observed_tokens",
        "priced_attempts",
        "unpriced_attempts",
        "estimated_cost",
    )
    result = {field: subtotal[field] for field in fields}
    if subtotal["estimated_cost"] is None and subtotal["observed_cost"] is not None:
        result["observed_cost"] = subtotal["observed_cost"]
    return result


def compact(data):
    """Preserva os totais e a previsão, com menos campos por modelo."""
    result = {key: value for key, value in data.items() if key != "details"}
    if "attempts" in data:
        result["priced_attempts"] = data["attempts"] - data["unpriced_attempts"]
    if "by_model" in data:
        result["by_model"] = [
            {"model": group["model"], **_compact_subtotal(group)} for group in data["by_model"]
        ]
    return result


def _coverage_gaps(subtotal):
    parts = []
    if unmeasured := subtotal["unmeasured_attempts"]:
        parts.append(f"tentativas sem medição de entrada ou saída {unmeasured}")
    if unpriced := subtotal["unpriced_attempts"]:
        parts.append(f"tentativas sem preço {unpriced}")
    return parts


def count_stdin():
    """A contagem é local. A instalação opcional e o preparo do vocabulário são explícitos."""
    content = sys.stdin.buffer.read(_JSON_LIMIT + 1)
    if len(content) > _JSON_LIMIT:
        raise ValueError("Envie no máximo 1 MiB de texto UTF-8.")
    try:
        text = content.decode("utf-8")
    except UnicodeError:
        raise ValueError("Envie um texto UTF-8.") from None
    cache = os.environ.get("TIKTOKEN_CACHE_DIR")
    message = "Prepare o tiktoken opcional e o cache de o200k_base conforme docs/consumo.md."
    if not cache or not Path(cache).is_absolute():
        raise ValueError(message)
    # Não dispare um download automático quando o cache ainda não existe.
    vocab = Path(cache) / "fb374d419588a4632f3f557e76b4b70aebbca790"
    if not vocab.is_file() or vocab.is_symlink() or vocab.stat().st_size > 5_000_000:
        raise ValueError(message)
    if (
        hashlib.sha256(vocab.read_bytes()).hexdigest()
        != "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
    ):
        raise ValueError(message)
    try:
        import tiktoken

        encoder = tiktoken.get_encoding("o200k_base")
    except (ImportError, ValueError, OSError):
        raise ValueError(message) from None
    return {
        "origin": "local-text",
        "encoding": encoder.name,
        "bytes": len(content),
        "text_tokens": len(encoder.encode_ordinary(text)),
    }


def run(a, repo, home):
    if a.count_stdin:
        if a.rates or a.details:
            raise ValueError("Tarifas e detalhes são opções de --state.")
        return count_stdin()
    state = read_json(input_path(a.state, repo, home))
    return summary(state, repo, details=a.details, rates=a.rates)


def human(data):
    if "text_tokens" in data:
        print(f"Texto local · {data['text_tokens']} tokens · {data['encoding']} · {data['bytes']} bytes")
        return

    def show(value):
        return value if value is not None else "indisponível"

    print("Tentativas com entrada e saída medidas ·", f"{data['measured_attempts']}/{data['attempts']}")
    print("Origens ·", ", ".join(data["origins"]) or "sem telemetria")
    totals = data["totals"]
    print(
        "Entrada ·",
        show(totals["input_tokens"]),
        "· dos quais em cache ·",
        show(totals["cached_input_tokens"]),
    )
    print(
        "Saída ·",
        show(totals["output_tokens"]),
        "· dos quais de raciocínio ·",
        show(totals["reasoning_output_tokens"]),
    )
    print(
        "Total de tokens ·", show(totals["total_tokens"]), "· custo estimado ·", show(data["estimated_cost"])
    )
    forecast_progress.human_comparison(data)
    if data["coverage"] == "partial":
        print("Subtotal das tentativas com entrada e saída ·", show(data["observed_tokens"]))
    if data["estimated_cost"] is None and data.get("observed_cost") is not None:
        print(
            f"Custo observado · {data['observed_cost']} em {data['priced_attempts']}/{data['attempts']} tentativas"
        )
    if gaps := _coverage_gaps(data):
        print(" · ".join(gaps).capitalize())
    for group in data.get("by_model", []):
        label = group["model"] or "desconhecido"
        cost = group["estimated_cost"]
        if cost is None and group["observed_cost"] is not None:
            display = f"custo observado {group['observed_cost']} em {group['priced_attempts']}/{group['attempts']} tentativas"
        else:
            display = f"custo estimado {show(cost)}"
        tokens = group["totals"]["total_tokens"]
        measured = f"{show(tokens)} tokens totais"
        if tokens is None and group["observed_tokens"] is not None:
            measured = f"{group['observed_tokens']} tokens observados"
        parts = [f"Modelo {label}", f"{group['attempts']} tentativas", measured, display]
        print(" · ".join([*parts, *_coverage_gaps(group)]))
    for row in data.get("details", []):
        print(
            f"  {row['step']} · {show(row['role'])} · {row['status']} · {show(row['total_tokens'])} tokens · {show(row['context_bytes'])} bytes de contexto"
            + _model_detail(row)
        )
