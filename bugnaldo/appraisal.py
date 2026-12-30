"""Parecer independente e consumo da revisão conjunta. Um registro por chamada."""

import os
import re
import secrets
import tempfile
import time
from pathlib import Path

from . import batch, codex_exec, combined, independent, integration, policy, usage
from .revision import digest
from .run_cli import _transaction, report_counts
from .workspace import clean, read_json, write_json

_LOG = "reviews.json"
_TYPE = "bugnaldo-reviews-v1"


def records(root, index):
    path = root / _LOG
    if not os.path.lexists(path):
        return []
    data = read_json(path)
    if (
        data.pop("digest", None) != digest(data)
        or data.get("type") != _TYPE
        or data.get("batch") != digest(index)
        or not isinstance(data.get("reviews"), list)
    ):
        raise ValueError("O histórico dos pareceres não corresponde a este lote.")
    return data["reviews"]


def _save(root, index, rows, *, update=True):
    payload = {"type": _TYPE, "batch": digest(index), "reviews": rows}
    write_json(root / _LOG, dict(payload, digest=digest(payload)), replace_draft=update)


def view(rows):
    if not rows:
        return None
    row = rows[-1]
    return {
        "attempts": len(rows),
        **{
            k: row[k]
            for k in ("revision", "status", "channel", "instance", "result", "targets", "ticket", "routing")
            if k in row
        },
    }


def tested(root, current, expected):
    assessment = combined.Assessment(root, current, expected)
    receipt = assessment.open(required=True)
    if not assessment.result()["eligible"] or not assessment.summary(receipt)["tests_passed"]:
        raise ValueError("Antes da revisão e entrega, conclua os testes combinados com sucesso.")
    return assessment, receipt


def _reserve(root, current, assessment, receipt, packet, internal):
    rows = records(root, current.index)
    if rows and rows[-1]["status"] == "running":
        raise ValueError("Há uma revisão ativa. Confira batch status --details.")
    row = {
        "revision": assessment.revision,
        "fingerprint": receipt["fingerprint"],
        "packet": digest(packet),
        "ticket": secrets.token_hex(16),
        "channel": "codex-exec" if internal else "client",
        "status": "running",
        "metrics": {"role": "reviewer", "started_ms": time.time_ns() // 1_000_000},
    }
    config = current.index.get("policy", {})
    if config.get("models"):
        row["routing"] = policy.review_choice(config, (job.plan["risk"] for job in current.jobs.values()))
        row["risk"] = row["routing"]["risk"]
        policy.record(config, row["metrics"], row["routing"])
    rows.append(row)
    return rows


def _active(rows, ticket, channel=None):
    if not rows or rows[-1].get("ticket") != ticket or rows[-1]["status"] != "running":
        raise ValueError("Ticket de revisão inválido ou encerrado.")
    if channel and rows[-1]["channel"] != channel:
        raise ValueError("Somente o canal que reservou a revisão pode responder.")
    return rows[-1]


def _finish(root, index, rows, instance, result, counts, targets=()):
    row = rows[-1]
    row.update(
        metrics=usage.finish(row, counts, internal=row["channel"] == "codex-exec"),
        instance=instance,
        status=result["outcome"],
        result={k: result[k] for k in ("outcome", "summary", "evidence")},
        targets=list(targets),
    )
    row.pop("ticket")
    _save(root, index, rows)
    return dict(view(rows), failed=row["status"] != "passed", verified=False)


def _blocked(message):
    return {"outcome": "blocked", "summary": message, "evidence": []}


def _confirm(root, current, row, dest):
    assessment, receipt = tested(root, current, row["revision"])
    if (
        receipt["fingerprint"] != row["fingerprint"]
        or integration.verify(dest, assessment.base, assessment.changes) != row["fingerprint"]
    ):
        raise ValueError("A cópia da revisão diverge da candidata testada.")
    packet = independent.packet(current, assessment)
    if digest(packet) != row["packet"]:
        raise ValueError("O pacote mudou durante a revisão.")
    return packet


def _fresh_instance(current, rows, instance):
    instance = clean(instance, 150)
    prior = {entry.get("instance") for entry in rows}
    for job in current.jobs.values():
        prior.update(entry.get("instance") for entry in [*job.state["steps"].values(), *job.state["history"]])
    if not re.fullmatch("[a-zA-Z0-9_./:-]+", instance) or instance in prior:
        raise ValueError("Informe um identificador válido de uma instância nova e independente.")
    return instance


def report(a, repo, root, home, current):
    rows = records(root, current.index)
    stopping = a.operation == "ai-review"
    row = _active(rows, a.stopped if stopping else a.ticket, None if stopping else "client")
    if a.expect is not None and a.expect != row["revision"]:
        raise ValueError("A revisão indicada não corresponde ao ticket.")
    if stopping:
        return _finish(
            root, current.index, rows, None, _blocked("Revisão interrompida pelo coordenador."), None
        )
    instance = _fresh_instance(current, rows, a.instance)
    counts = report_counts(a, repo, home)
    if a.model is not None:
        policy.record(current.index.get("policy", {}), row["metrics"], actual_model=a.model)
    try:
        packet = _confirm(root, current, row, root / ("review-" + a.ticket))
    except (ValueError, OSError):
        return _finish(root, current.index, rows, instance, _blocked("Cópia ou revisão inválida."), counts)
    result = independent.validate(
        packet, {"outcome": a.outcome, "summary": a.summary, "evidence": a.evidence}
    )
    independent.check_locations(root / ("review-" + a.ticket) / "trees" / "combined", result)
    return _finish(
        root, current.index, rows, instance, result, counts, independent.failed_tasks(packet, result)
    )


def start(a, repo, root, refresh):
    if not 1 <= a.timeout <= 3600:
        raise ValueError("Informe um prazo de 1 a 3600 segundos.")
    if a.allow_exec:
        codex_exec.check_review_home()
    # Somente o modo síncrono pode descartar sua própria cópia ao sair.
    with tempfile.TemporaryDirectory(prefix="bugnaldo-review-", dir="/tmp") as tmp:
        with _transaction(root / batch._INDEX):
            current = refresh()
            assessment, receipt = tested(root, current, a.expect)
            packet = independent.packet(current, assessment)
            rows = _reserve(root, current, assessment, receipt, packet, a.allow_exec)
            row = rows[-1]
            ticket = row["ticket"]
            dest = Path(tmp) / "candidate" if a.allow_exec else root / ("review-" + ticket)
            tree = integration.materialize(repo, dest, assessment.base, assessment.changes)
            _confirm(root, refresh(), row, dest)
            _save(root, current.index, rows, update=len(rows) > 1)
            if a.dispatch:
                return {
                    "status": "running",
                    "channel": "client",
                    "verified": False,
                    "revision": row["revision"],
                    "ticket": ticket,
                    "worktree": str(tree),
                    **({"routing": row["routing"]} if "routing" in row else {}),
                    "packet": packet,
                }

        # O lock é liberado durante a chamada. Uma falha também pode ter custo.
        try:
            model = row.get("routing", {}).get("model")
            result = independent.execute(
                tree, packet, timeout=a.timeout, **({"model": model} if model else {})
            )
            counts = result.pop("usage", None)
        except (OSError, ValueError) as error:
            result = _blocked(str(error) if isinstance(error, ValueError) else "Falha ao iniciar o revisor.")
            counts = getattr(error, "usage", None)
        with _transaction(root / batch._INDEX):
            rows = records(root, current.index)
            row = _active(rows, ticket, "codex-exec")
            instance = "exec-" + secrets.token_hex(12)
            try:
                _confirm(root, refresh(), row, dest)
            except (OSError, ValueError):
                result = _blocked("A candidata ou os testes mudaram durante a revisão.")
            return _finish(
                root, current.index, rows, instance, result, counts, independent.failed_tasks(packet, result)
            )
