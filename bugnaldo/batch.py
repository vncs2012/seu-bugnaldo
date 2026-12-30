"""Um único coordenador local para tarefas que compartilham o mesmo commit."""

import os
from dataclasses import dataclass
from pathlib import Path

from . import conflicts, orchestration as flow, policy, revision, usage, worktrees
from .workspace import project_id, read_json, write_json

_INDEX = "batch.json"
_TYPE = "bugnaldo-batch-v1"


def _request(task, limit, config=None):
    # Cada tarefa ocupa uma vaga por vez, inclusive em QA e revisão.
    request = {key: task[key] for key in ("task", "scope", "risk", "accept")} | {
        "parallel": 1,
        "limit": limit,
    }
    if config:
        request["policy"] = policy.for_task(config, task)
    return request


def _prepare(repo, team, manifest, parallel, limit):
    if type(parallel) is not int or not 1 <= parallel <= 3 or type(limit) is not int:
        raise ValueError("Use de 1 a 3 tarefas simultâneas e um limite inteiro.")
    tasks = conflicts.validate(repo, manifest)
    for task in tasks:
        plan = flow._plan(team, _request(task, limit))
        if task["scope"] and "scoped-edit" not in plan["code_access"].values():
            raise ValueError("Em uma tarefa de leitura, use reads em vez de scope.")
        notes = {n["path"] for n in team["knowledge"] if set(n["roles"]).intersection(plan["roles"])}
        task["reads"] = revision.validate_scope(
            repo, sorted(set(task["reads"]) | (notes - set(task["scope"])))
        )
    return tasks


def _with_index(snapshot, staged):
    return dict(snapshot, revision=revision.digest([snapshot["revision"], staged]))


def prepare(repo, team, manifest, parallel, limit, root=None, *, config=None):
    tasks = _prepare(repo, team, manifest, parallel, limit)
    config = config or {}
    previews = {}
    risks = []
    for task in tasks:
        local = policy.for_task(config, task)
        if local:
            plan = flow._plan(team, _request(task, limit))
            risks.append(plan["risk"])
            previews[task["id"]] = policy.preview(local, plan)
    review = {}
    if config.get("models"):
        try:
            review["review_routing"] = policy.review_choice(config, risks)
        except ValueError as error:
            review["warnings"] = [f"Parecer independente indisponível neste catálogo. {error}"]
    base = worktrees.head(repo)
    ids = [t["id"] for t in tasks]
    collisions = conflicts.analyze(tasks)
    if root is None:
        return {
            "base": base,
            "status": "conflict" if collisions else "planned",
            **review,
            "parallel": parallel,
            "tasks": [dict(t, **previews.get(t["id"], {})) for t in tasks],
            "conflicts": collisions,
            "ready": conflicts.ready(tasks, dict.fromkeys(ids, "pending"), collisions, parallel),
        }
    if collisions:
        raise ValueError("Há conflitos de escopo. Confira batch plan antes de criar o lote.")
    if root.exists() or not root.parent.is_dir():
        raise ValueError("Escolha uma pasta nova em um diretório de laboratório existente.")
    root.mkdir(mode=0o700)
    worktrees.create(repo, root, ids, base)
    index = {
        "type": _TYPE,
        "project": project_id(repo),
        "lab": project_id(root),
        "team": revision.digest(team),
        "base": base,
        "parallel": parallel,
        "limit": limit,
        "tasks": tasks,
    }
    policy.attach(index, config)
    for task in tasks:
        key = task["id"]
        tree = root / "trees" / key
        changed, staged = worktrees.inspect_revision(root, key, base)
        if changed:
            raise ValueError("A worktree recém-criada contém alterações. Confira o laboratório.")
        revision.validate_scope(tree, task["reads"])
        state = flow.start(
            tree, dict(team, project=project_id(tree)), _request(task, limit, index.get("policy"))
        )
        state["snapshot"] = _with_index(state["snapshot"], staged)
        write_json(root / f"run-{key}.json", state)
    if worktrees.head(repo) != base:
        raise ValueError("O HEAD mudou durante a preparação. Confira a origem e use outro laboratório.")
    # O índice é criado por último. Um laboratório parcial nunca libera trabalho.
    write_json(root / _INDEX, {**index, "digest": revision.digest(index)})
    return {**Batch(repo, team, root).view(), **review}


def _load(repo, team, root):
    index = read_json(root / _INDEX)
    if (
        index.pop("digest", None) != revision.digest(index)
        or index.get("type") != _TYPE
        or index.get("project") != project_id(repo)
        or index.get("lab") != project_id(root)
        or index.get("team") != revision.digest(team)
        or not {"base", "parallel", "limit", "tasks"} <= index.keys()
    ):
        raise ValueError("Índice, checkout ou equipe divergente. Confira o lote.")
    tasks = _prepare(repo, team, {"tasks": index["tasks"]}, index["parallel"], index["limit"])
    if tasks != index["tasks"] or conflicts.analyze(tasks):
        raise ValueError("O contrato das tarefas mudou.")
    return index


@dataclass
class Job:
    tree: Path
    team: dict
    path: Path
    state: dict
    plan: dict
    layout: dict
    current: dict
    view: dict

    def save(self):
        write_json(self.path, self.state, replace_draft=True)


class Batch:
    """Instantâneo breve. O chamador mantém o lock de diretório até gravar as reservas ou os relatos."""

    def __init__(self, repo, team, root):
        if os.path.lexists(root / "rework-pending.json"):
            raise ValueError("Retrabalho interrompido. Retome com batch rework --resume.")
        self.index = _load(repo, team, root)
        self.jobs = {}
        self.changed = {}
        self.reasons = {}
        self.statuses = {}
        self.running = set()
        base = self.index["base"]
        self.drift = worktrees.head(repo) != base
        tasks = self.index["tasks"]
        for task in tasks:
            key = task["id"]
            tree = root / "trees" / key
            path = root / f"run-{key}.json"
            state = read_json(path)
            if state.get("request") != _request(task, self.index["limit"], self.index.get("policy")):
                raise ValueError("O pedido do estado diverge do lote.")
            # Restaurar o contrato mesmo quando a pasta sumiu. Só o caminho
            # esperado pode voltar a receber trabalho após a inspeção Git.
            local = dict(team, project=state.get("project"))
            plan, layout = flow.restore(local, state)
            if any(row["status"] == "running" for row in state["steps"].values()):
                self.running.add(key)
            try:
                self.changed[key], staged = worktrees.inspect_revision(root, key, base)
                if project_id(tree) != local["project"]:
                    raise ValueError("A execução pertence a outra worktree.")
                current = _with_index(revision.snapshot(tree, task["scope"]), staged)
                view = flow.status(state, plan, layout, current)
            except (ValueError, OSError, RuntimeError):
                current = {}
                view = {"status": "stale", "ready": [], "stale_reason": "Worktree não pôde ser validada."}
            self.jobs[key] = Job(tree, local, path, state, plan, layout, current, view)
            phase = view["status"]
            if self.drift:
                self.reasons[key] = "O HEAD da origem mudou."
            elif phase == "stale":
                self.reasons[key] = view["stale_reason"]
            self.statuses[key] = {
                "reported": "reported",
                "halted": "blocked",
                "stale": "stale",
                "active": "running" if key in self.running else "pending",
            }[phase]
        self.collisions = conflicts.analyze(tasks, self.changed)
        for conflict in self.collisions:
            for key in conflict["tasks"]:
                self.reasons.setdefault(key, "Conflito de arquivos no lote.")
        # Uma revisão vencida também invalida os relatos que dependiam dela.
        for _ in tasks:
            prior = len(self.reasons)
            for task in tasks:
                if self.reasons.keys() & set(task["depends_on"]):
                    self.reasons.setdefault(task["id"], "Uma dependência perdeu a validade.")
            if prior == len(self.reasons):
                break
        self.statuses.update(dict.fromkeys(self.reasons, "stale"))
        # Uma instância com alterações indevidas ainda pode estar viva.
        occupied = {**self.statuses, **dict.fromkeys(self.running, "running")}
        self.ready = conflicts.ready(tasks, occupied, self.collisions, self.index["parallel"])

    def view(self, details=False):
        rows = []
        for key, job in self.jobs.items():
            ready = job.view["ready"]
            row = {
                "id": key,
                "status": self.statuses[key],
                "changed": self.changed.get(key),
                "step": ready[0] if ready and key in self.ready else None,
            }
            if "budget" in job.view:
                row["budget"] = job.view["budget"]
                if "forecast" in job.view and key not in self.reasons:
                    row["forecast"] = job.view["forecast"]
                if job.view.get("blocked_steps"):
                    row["blocked_steps"] = job.view["blocked_steps"]
                if row["step"]:
                    row["routing"] = job.view["routing"][row["step"]]
            if key in self.reasons:
                row["reason"] = self.reasons[key]
            if row["step"]:
                step = job.layout[row["step"]]
                row.update(role=step["role"], code_access=step["code_access"])
            if details:
                row["worktree"] = str(job.tree)
                if self.changed.get(key) is not None:
                    row["usage"] = usage.summary(job.state, job.tree, details=True)
                if key not in self.reasons:
                    row["execution"] = flow.status(job.state, job.plan, job.layout, job.current, details=True)
            rows.append(row)
        if self.reasons:
            phase = "stale"
        elif "blocked" in self.statuses.values():
            phase = "blocked"
        elif all(value == "reported" for value in self.statuses.values()):
            phase = "reported"
        else:
            phase = "active"
        return {
            "status": phase,
            "base": self.index["base"],
            "parallel": self.index["parallel"],
            "ready": self.ready,
            "running": sorted(self.running),
            "tasks": rows,
            "conflicts": self.collisions,
            "verified": False,
        }

    def reserve(self, keys, *, agent=None, brief=False, codex=False, allow_edit=False, focus=True):
        for key in keys:
            if key in self.jobs and key not in self.ready and self.jobs[key].view.get("blocked_steps"):
                raise ValueError(next(iter(self.jobs[key].view["blocked_steps"].values())))
        if not keys or len(set(keys)) != len(keys) or not set(keys) <= set(self.ready):
            raise ValueError(
                "Escolha tarefas de ready em batch status. Confira vagas, dependências e conflitos."
            )
        reservations = {}
        for key in keys:
            job = self.jobs[key]
            reservations[key] = flow.reserve(
                job.tree,
                job.team,
                job.state,
                job.plan,
                job.layout,
                job.current,
                step=None,
                agent=agent,
                brief=brief,
                codex=codex,
                allow_edit=allow_edit,
                focus=focus,
            )
        # Validar a rodada inteira antes de gravar a primeira reserva.
        for key in keys:
            self.jobs[key].save()
        return reservations

    def report(self, key, reply):
        if key not in self.jobs:
            raise ValueError("Tarefa desconhecida.")
        job = self.jobs[key]
        current = job.current
        if key in self.reasons:
            if reply.get("internal") or reply["result"]["outcome"] != "blocked":
                raise ValueError(
                    "Revisão inválida. Confira batch status e registre blocked quando a instância parar."
                )
            # O cliente confirmou a parada. Liberar apenas a vaga da reserva correspondente.
            current = job.state["snapshot"]
            reply = dict(reply, result={"outcome": "blocked", "summary": "Revisão inválida.", "evidence": []})
        if any(
            row.get("instance") == reply["instance"]
            for other in self.jobs.values()
            for row in [*other.state["steps"].values(), *other.state["history"]]
        ):
            raise ValueError("Cada etapa do lote precisa de uma instância independente.")
        step = flow.report(job.state, job.layout, current, **reply)
        job.save()
        return step

    def retry(self, key, step, stopped):
        if key not in self.jobs or key in self.reasons:
            raise ValueError("Tarefa inválida ou desatualizada.")
        job = self.jobs[key]
        if job.current != job.state["snapshot"]:
            raise ValueError("O candidato mudou durante a reserva. Confira a worktree antes de replanejar.")
        flow.retry(job.state, step, stopped)
        job.save()


def check_root(root):
    info = root.stat()
    if not root.is_dir() or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("Use o diretório privado do lote com permissões 0700.")
