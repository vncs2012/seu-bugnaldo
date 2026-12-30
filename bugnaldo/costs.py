"""Agrega o consumo medido das tarefas e das revisões compartilhadas de um lote."""

import re
from collections import Counter

from . import forecast_progress, usage

_FIELDS = (*usage._FIELDS, "total_tokens", "elapsed_ms")


def _subtotal(rows, rates):
    totals = {}
    observed = {}
    for field in _FIELDS:
        measured = [row[field] for row in rows if row[field] is not None]
        observed[field] = sum(measured) if measured else None
        totals[field] = observed[field] if len(measured) == len(rows) else None

    origins = sorted({row["origin"] for row in rows if row["origin"]})
    measured_attempts = sum(row["total_tokens"] is not None for row in rows)
    coverage = "unavailable"
    if origins:
        coverage = "complete" if measured_attempts == len(rows) else "partial"

    return {
        "attempts": len(rows),
        "retries": sum(row.get("rework", False) for row in rows),
        "measured_attempts": measured_attempts,
        "unmeasured_attempts": len(rows) - measured_attempts,
        "coverage": coverage,
        "origins": origins,
        "observed_tokens": observed["total_tokens"],
        "observed": observed,
        "totals": totals,
        **usage._pricing(rows, rates),
    }


def _task_rows(state, rates):
    attempts = Counter()
    rows = usage._rows(state, rates)
    for row in rows:
        step = row["step"]
        attempts[step] += 1
        row.update(attempt=attempts[step], rework=attempts[step] > 1)
    return rows


def _review_row(entry, attempt, rates):
    if not isinstance(entry, dict):
        raise ValueError("Revisão de uso inválida.")
    revision = entry.get("revision")
    if not isinstance(revision, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", revision):
        raise ValueError("Identificador de revisão inválido.")
    row = usage._attempt_row(entry, rates)
    if row["role"] != "reviewer":
        raise ValueError("Papel inválido na revisão de uso.")
    # Não propagar relatos, reservas ou outros dados da revisão para a saída.
    fields = ("role", "status", "origin", *_FIELDS, "model", "actual_model", "rates", "estimated_cost")
    return {
        "revision": revision,
        "attempt": attempt,
        **{field: row[field] for field in fields if field in row},
    }


def summary(current, reviews, *, details=False, rates=None):
    """Agrupa tentativas por tarefa e revisões iniciadas, em ordem de reserva."""
    rates = usage._rates(rates)
    tasks = []
    task_rows = []
    rework_rows = []
    for key, job in current.jobs.items():
        rows = _task_rows(job.state, rates)
        first = [row for row in rows if not row["rework"]]
        repeated = [row for row in rows if row["rework"]]
        task = {
            "id": key,
            "subtotal": _subtotal(rows, rates),
            "first_attempts": _subtotal(first, rates),
            "rework": _subtotal(repeated, rates),
        }
        task.update(forecast_progress.comparison(job.state, task["subtotal"]["totals"]))
        if details:
            task["details"] = rows
        tasks.append(task)
        task_rows.extend(rows)
        rework_rows.extend(repeated)

    review_rows = [_review_row(entry, attempt, rates) for attempt, entry in enumerate(reviews, 1)]
    shared = {
        "subtotal": _subtotal(review_rows, rates),
        "additional": _subtotal(review_rows[1:], rates),
    }
    if details:
        shared["details"] = review_rows
    all_rows = task_rows + review_rows
    total = _subtotal(all_rows, rates)
    if any(map(usage._has_model, all_rows)):
        total["by_model"] = usage._by_model(all_rows, lambda group: _subtotal(group, rates))
    return {
        "tasks": tasks,
        "shared_reviews": shared,
        "rework": _subtotal(rework_rows, rates),
        "total": total,
    }


def compact(data):
    """Resumo para o coordenador, preservando as lacunas de medição."""

    def brief(subtotal):
        if not subtotal["attempts"]:
            return {
                field: subtotal[field] for field in ("attempts", "unmeasured_attempts", "unpriced_attempts")
            }
        return usage._compact_subtotal(subtotal)

    total = brief(data["total"])
    if "by_model" in data["total"]:
        total["by_model"] = [{"model": group["model"], **brief(group)} for group in data["total"]["by_model"]]
    return {
        "tasks": [
            {
                "id": task["id"],
                "subtotal": brief(task["subtotal"]),
                "rework": brief(task["rework"]),
                **({"forecast": task["forecast"]} if "forecast" in task else {}),
            }
            for task in data["tasks"]
        ],
        "rework": brief(data["rework"]),
        "shared_reviews": {
            field: brief(data["shared_reviews"][field]) for field in ("subtotal", "additional")
        },
        "total": total,
    }


def _show(value):
    return "indisponível" if value is None else str(value)


def _print_subtotal(label, data):
    if not data["attempts"]:
        print(f"{label} · sem tentativas")
        return
    totals = data["totals"]
    print(
        f"{label} · tentativas {data['attempts']}"
        f" · {data['measured_attempts']} com entrada e saída medidas"
        f" · tokens totais {_show(totals['total_tokens'])}"
        f" · cache total {_show(totals['cached_input_tokens'])}"
        f" · custo estimado total {_show(data['estimated_cost'])}"
    )
    observed = data["observed"]
    parts = []
    for field, label in (("total_tokens", "tokens observados"), ("cached_input_tokens", "cache observado")):
        if totals[field] is None and observed[field] is not None:
            parts.append(f"{label} {observed[field]}")
    if data["estimated_cost"] is None and data["observed_cost"] is not None:
        parts.append(
            f"custo observado {data['observed_cost']} em {data['priced_attempts']}/{data['attempts']} tentativas"
        )
    parts.extend(usage._coverage_gaps(data))
    if parts:
        print("  " + " · ".join(parts))


def _print_attempt(label, row):
    print(
        f"    {label} · tentativa {row['attempt']} · {row['status']}"
        f" · {_show(row['total_tokens'])} tokens · origem {_show(row['origin'])}" + usage._model_detail(row)
    )


def human(data):
    for task in data["tasks"]:
        _print_subtotal(f"Tarefa {task['id']}", task["subtotal"])
        forecast_progress.human_comparison(task)
        _print_subtotal("  Primeiras tentativas", task["first_attempts"])
        _print_subtotal("  Retrabalho", task["rework"])
        for row in task.get("details", []):
            _print_attempt(row["step"], row)
    shared = data["shared_reviews"]
    _print_subtotal("Revisões compartilhadas", shared["subtotal"])
    _print_subtotal("  Revisões adicionais", shared["additional"])
    for row in shared.get("details", []):
        _print_attempt(row["revision"], row)
    _print_subtotal("Retrabalho das tarefas no lote", data["rework"])
    _print_subtotal("Total do lote", data["total"])
    for group in data["total"].get("by_model", []):
        model = group["model"] or "desconhecido"
        _print_subtotal(f"  Modelo {model}", group)
