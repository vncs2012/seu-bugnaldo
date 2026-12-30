"""Reabre somente o trabalho atingido, com diagnóstico e histórico por tentativa."""

import os
import re
import secrets
from copy import deepcopy

from . import batch, combined
from .revision import digest
from .team import slug
from .workspace import clean, read_json, write_json

_PENDING = "rework-pending.json"


def _signals(current, assessment):
    signals = {}
    issues = []
    report = assessment.report
    for key in report["blocked_tasks"]:
        signals[key] = ["Revisão automática bloqueada."]
    for item in report["findings"]:
        key = item["task"]
        if item["severity"] == "blocker" and len(signals[key]) < 4:
            line = f" linha {item['line']}" if item["line"] else ""
            signals[key].append(f"{item['path']}{line} ({item['code']})")
    for key, job in current.jobs.items():
        for step, row in job.state["steps"].items():
            if row["status"] == "failed" and job.layout[step]["phase"] != "preparation":
                signals.setdefault(key, []).append(f"Falha na etapa {step} de {job.layout[step]['role']}.")
    paths = {c["path"]: c["task"] for c in assessment.changes}
    owners = set(paths.values())
    for run in combined.last_runs(assessment.open()):
        if run["classification"] == "inconclusive":
            issues.append("Resultado inconclusivo. Confira a base, o comando e o ambiente.")
        if run["classification"] != "regression":
            continue
        locations = [item for item in run["candidate"]["locations"] if item["path"] in paths]
        passed = {item["without"] for item in run["probes"] if item["status"] == "passed"}
        suggests = passed or {paths[item["path"]] for item in locations}
        if len(passed) > 1:
            issues.append("Mais de uma retirada resolveu o teste. Confira a interação e restrinja com --id.")
        if not suggests and len(owners) == 1:
            suggests = owners
        if not suggests:
            issues.append(
                "Regressão sem responsável identificado. Use --diagnose no teste ou indique --id e --reason."
            )
        for key in sorted(suggests):
            reasons = signals.setdefault(key, [])
            reasons.append("O teste passou sem esta tarefa." if key in passed else "Regressão na combinação.")
            for item in locations:
                if paths[item["path"]] == key and len(reasons) < 4:
                    reasons.append(f"{item['path']} linha {item['line']}")
    return signals, issues


def propose(current, assessment, selected, reason, review=None):
    signals, issues = _signals(current, assessment)
    if review and review["revision"] == assessment.revision and review["status"] == "failed":
        for key in review["targets"]:
            # Não transformar a saída livre do revisor em instruções para outro agente.
            signals.setdefault(key, []).append(
                "O parecer independente apontou falha nos critérios desta tarefa."
            )
        issues.append(
            "Confira as evidências em batch status --details. Use --reason para orientar a correção."
        )
    editable = {k for k, job in current.jobs.items() if job.state["request"]["scope"]}
    for key in sorted(set(signals) - editable):
        issues.append(f"{key} é de leitura. Confira o relato e use batch retry quando aplicável.")
    targets = set(signals) & editable
    if selected:
        if not set(selected) <= editable:
            raise ValueError("Escolha somente tarefas de implementação deste lote.")
        if not set(selected) <= targets and not reason:
            raise ValueError("Para direcionar a correção manualmente, informe também --reason.")
        targets = set(selected)
    if reason:
        note = clean(reason, 350)
        for key in targets:
            signals.setdefault(key, []).insert(0, note)
    affected = set(targets)
    for _ in current.jobs:
        for task in current.index["tasks"]:
            if affected.intersection(task["depends_on"]):
                affected.add(task["id"])
    reopen = {}
    for key, job in current.jobs.items():
        if key not in affected:
            continue
        resets = []
        for step, spec in job.layout.items():
            if spec["phase"] == "preparation" or job.state["steps"][step]["status"] == "pending":
                continue
            if key in targets or spec["code_access"] == "read-only":
                resets.append(step)
        if key in targets and not any(job.layout[s]["code_access"] == "scoped-edit" for s in resets):
            raise ValueError("A implementação ainda não tem tentativa a corrigir. Confira batch status.")
        if resets:
            reopen[key] = resets
    notes = {key: clean(" ".join(signals[key])[:500]) for key in sorted(targets)}
    proposal = {
        "status": "proposed" if reopen else "no_target",
        "verified": False,
        "revision": assessment.revision,
        "targets": sorted(targets),
        "reopen": reopen,
        "preserved": sorted(set(current.jobs) - reopen.keys()),
        "notes": notes,
        "issues": issues,
    }
    return dict(proposal, proposal=digest(proposal))


def _replace(root, transaction):
    folder = transaction.get("folder")
    if not isinstance(folder, str) or not re.fullmatch("repair-[0-9a-f]{16}", folder):
        raise ValueError("Diretório inválido para recuperação do retrabalho.")
    directory = root / folder
    if directory.is_symlink():
        raise ValueError("O diretório do retrabalho foi substituído.")
    batch.check_root(directory)
    moves = []
    for key, hashes in transaction["changes"].items():
        filename = f"run-{slug(key)}.json"
        target = root / filename
        actual = digest(read_json(target))
        if actual == hashes["after"]:
            continue
        source = directory / filename
        if actual != hashes["before"] or digest(read_json(source)) != hashes["after"]:
            raise ValueError("Um estado mudou durante o retrabalho. Preserve o lote para conferência.")
        moves.append((source, target))
    for source, target in moves:
        os.replace(source, target)
    os.replace(root / _PENDING, directory / "applied.json")


def resume(repo, team, root):
    index = batch._load(repo, team, root)
    transaction = read_json(root / _PENDING)
    if (
        transaction.pop("digest", None) != digest(transaction)
        or transaction.get("batch") != digest(index)
        or not isinstance(transaction.get("changes"), dict)
    ):
        raise ValueError("Transação de retrabalho inválida.")
    _replace(root, transaction)
    return {"status": "resumed", "verified": False, "reopened": sorted(transaction["changes"])}


def apply(root, current, proposal):
    if not proposal["reopen"]:
        raise ValueError("Não há correção identificada. Indique --id e --reason se isolou a causa.")
    folder = root / ("repair-" + secrets.token_hex(8))
    folder.mkdir(mode=0o700)
    changes = {}
    for key, resets in proposal["reopen"].items():
        job = current.jobs[key]
        state = deepcopy(job.state)
        if len(state["history"]) + len(resets) > 32:
            raise ValueError("Limite de tentativas atingido. Revise o plano do lote.")
        for step in resets:
            state["history"].append({"id": step, **state["steps"][step], "rework": proposal["revision"]})
            state["steps"][step] = {"status": "pending"}
        if key in proposal["targets"]:
            state["correction"] = proposal["notes"][key]
        write_json(folder / job.path.name, state)
        changes[key] = {"before": digest(job.state), "after": digest(state)}
    # O marcador impede que outro comando consuma uma transição parcial após uma interrupção.
    transaction = {"batch": digest(current.index), "folder": folder.name, "changes": changes}
    write_json(root / _PENDING, dict(transaction, digest=digest(transaction)))
    _replace(root, transaction)
    return dict(proposal, status="reopened")
