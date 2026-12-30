"""Aprendizado local, agregado e explícito. Não importa diálogos nem conteúdo do projeto."""

import os
import re
from pathlib import Path

from . import batch, batch_cli, orchestration, policy, run_cli, usage
from .revision import digest, snapshot, team_identity
from .team import AGENT, SLUG
from .workspace import clean, read_json, write_json

_TYPE = "bugnaldo-learning-v1"
_KEYS = ("agent", "role", "model", "risk")
_COUNTERS = ("passed", "failed", "reworked", "measured", "tokens")


def add_parser(actions, command):
    p = command(actions, "learn", "Reunir resultados por agente, papel, risco e modelo")
    p.add_argument("--team", type=Path, required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--state", type=Path, help="execução individual")
    group.add_argument("--dir", type=Path, help="diretório de lote")
    p.add_argument("--out", type=Path, required=True, help="histórico local fora do projeto")
    p.add_argument("--apply", action="store_true", help="incorporar as medições ao histórico")


def _key(row):
    return tuple(row[field] for field in _KEYS)


def _validate(row):
    if (
        not isinstance(row, dict)
        or set(row) != set(_KEYS + _COUNTERS)
        or not AGENT.fullmatch(clean(row["agent"]))
        or not SLUG.fullmatch(clean(row["role"]))
        or row["risk"] not in ("low", "normal", "high")
        or any(type(row[k]) is not int or not 0 <= row[k] < 2**100 for k in _COUNTERS)
        or row["measured"] > row["passed"] + row["failed"] + row["reworked"]
        or not row["measured"]
        and row["tokens"]
    ):
        raise ValueError("Histórico de desempenho inválido.")
    policy.identifier(row["model"])


def _read(path, team):
    data = read_json(path)
    if (
        data.pop("digest", None) != digest(data)
        or data.get("type") != _TYPE
        or data.get("team") != team_identity(team)
        or data.get("project") != team["project"]
        or not isinstance(data.get("sources"), dict)
    ):
        raise ValueError("Histórico alterado ou de outro checkout ou equipe.")
    for session, rows in data["sources"].items():
        if not re.fullmatch("[a-f0-9]{32}", session) or not isinstance(rows, list):
            raise ValueError("Fonte de histórico inválida.")
        for row in rows:
            _validate(row)
    return data["sources"]


def _group(rows):
    groups = {}
    for row in rows:
        target = groups.setdefault(_key(row), {k: row[k] for k in _KEYS} | dict.fromkeys(_COUNTERS, 0))
        for key in _COUNTERS:
            target[key] += row[key]
    return [groups[k] for k in sorted(groups)]


def load(path, team, models):
    known = {model["id"] for model in models}
    rows = []
    samples = {}
    for items in _read(path, team).values():
        for row in _group(item for item in items if item["model"] in known):
            rows.append(row)
            measured = row["measured"]
            if measured:
                # A amostra representa a fonte inteira para esta combinação.
                samples.setdefault(_key(row), []).append((row["tokens"] + measured - 1) // measured)

    groups = _group(rows)
    for row in groups:
        values = sorted(samples.get(_key(row), ()))
        count = len(values)
        # Arredondar cada média para cima preserva a ordem do percentil.
        rank = (4 * count + 4) // 5
        row.update(measured_sources=count, p80=values[rank - 1] if count else 0)
    return groups


def _observations(state, plan, layout):
    # Um teste que encontrou um defeito cumpriu sua função. Não premiar implementações
    # posteriormente reabertas, nem penalizar uma verificação repetida por dependência.
    attempts = [*state["history"], *({"id": key, **row} for key, row in state["steps"].items())]
    reported = all(row["status"] == "passed" for row in state["steps"].values())
    for row in attempts:
        if row["status"] not in ("passed", "failed"):
            continue
        metrics = row.get("metrics", {})
        model = metrics.get("actual_model") or metrics.get("model")
        if not model:
            continue
        if not isinstance(row.get("id"), str) or row["id"] not in layout:
            raise ValueError("Etapa desconhecida no histórico da execução.")
        spec = layout[row["id"]]
        role = spec["role"]
        outcome = "passed"
        if spec["code_access"] == "scoped-edit":
            if row["status"] == "failed":
                outcome = "failed"
            elif "rework" in row:
                outcome = "reworked"
            elif not reported:
                continue  # Não creditar uma implementação enquanto a validação estiver pendente.
        counts = usage._attempt_row(row)
        tokens = counts["total_tokens"]
        result = dict.fromkeys(_COUNTERS, 0)
        result.update(
            agent=plan["agents"][role]["name"],
            role=role,
            model=model,
            risk=plan["risk"],
            measured=int(tokens is not None),
            tokens=tokens or 0,
        )
        result[outcome] = 1
        _validate(result)
        yield result


def _source(a, repo, home, team, out):
    if a.state:
        path = usage.input_path(a.state, repo, home)
        if path == out:
            raise ValueError("Separe o estado e o histórico.")
        with run_cli._transaction(path):
            state = read_json(path)
            plan, layout = orchestration.restore(team, state)
            view = orchestration.status(state, plan, layout, snapshot(repo, state["request"]["scope"]))
            if view["status"] not in ("reported", "halted") or any(
                s["status"] == "running" for s in view["steps"]
            ):
                raise ValueError("Conclua as etapas e confira a revisão antes de aprender.")
            return state["request"].get("policy", {}), _group(_observations(state, plan, layout))
    root = batch_cli._lab(a.dir, repo, home)
    batch.check_root(root)
    if out.is_relative_to(root):
        raise ValueError("Salve o histórico fora do lote.")
    with run_cli._transaction(root / batch._INDEX):
        current = batch.Batch(repo, team, root)
        if (
            current.running
            or current.reasons
            or not all(s in ("reported", "blocked") for s in current.statuses.values())
        ):
            raise ValueError("Use um lote estável, sem reservas ativas nem etapas pendentes.")
        from . import appraisal

        rows = [
            row for job in current.jobs.values() for row in _observations(job.state, job.plan, job.layout)
        ]
        for entry in appraisal.records(root, current.index):
            if entry["status"] == "running":
                raise ValueError("Aguarde a revisão independente.")
            if entry["status"] in ("passed", "failed") and "risk" in entry:
                review = usage._attempt_row(entry)
                tokens = review["total_tokens"]
                rows.append(
                    dict(
                        agent="independent-review",
                        role="reviewer",
                        risk=entry["risk"],
                        model=review.get("actual_model") or review["model"],
                        passed=1,
                        failed=0,
                        reworked=0,
                        measured=int(tokens is not None),
                        tokens=tokens or 0,
                    )
                )
        return current.index.get("policy", {}), _group(rows)


def run(a, repo, home, team):
    out = batch_cli._lab(a.out, repo, home)
    if not out.parent.is_dir() or out == a.team.expanduser().resolve():
        raise ValueError("Use um histórico separado da equipe em uma pasta existente.")
    config, rows = _source(a, repo, home, team, out)
    session = config.get("session")
    if not isinstance(session, str) or not re.fullmatch("[a-f0-9]{32}", session) or not rows:
        raise ValueError(
            "Não há tentativas com modelo atribuído. Configure os modelos da equipe ou inicie com --policy."
        )
    with run_cli._transaction(out):
        exists = os.path.lexists(out)
        sources = _read(out, team) if exists else {}
        changed = sources.get(session) != rows
        sources[session] = rows
        if a.apply and changed:
            data = {
                "type": _TYPE,
                "project": team["project"],
                "team": team_identity(team),
                "sources": sources,
            }
            write_json(out, dict(data, digest=digest(data)), replace_draft=exists)
    return {"applied": a.apply and changed, "changed": changed, "sources": len(sources), "observations": rows}


def human(data):
    print("Histórico ·", "atualizado" if data["applied"] else "prévia" if data["changed"] else "sem mudanças")
    for item in data["observations"]:
        print(
            " ",
            item["agent"],
            item["model"],
            item["risk"],
            "· concluídas",
            item["passed"],
            "· falhas",
            item["failed"],
            "· reabertas",
            item["reworked"],
            "· medidas",
            item["measured"],
        )
