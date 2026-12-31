"""Fluxo de execução por meio do cliente ou do Codex CLI."""

import os
import secrets
from contextlib import contextmanager
from pathlib import Path

from . import brief, policy, usage
from . import orchestration as flow
from .revision import snapshot
from .team import strings
from .workspace import clean, external, read_json, write_json


def add_parser(actions, command):
    root = actions.add_parser("run", help="Coordenar etapas no Codex com estado explícito")
    subs = root.add_subparsers(dest="operation", required=True)
    for name, help_text in (
        ("start", "Registrar a tarefa e seu escopo sem iniciar agentes"),
        ("next", "Consultar a próxima decisão sem reservar ou executar"),
        ("status", "Conferir etapas, pendências e revisão atual"),
        ("resume", "Retomar uma execução a partir das pendências válidas, sem iniciar agentes"),
        ("dispatch", "Reservar uma etapa para delegação pelo cliente"),
        ("report", "Registrar a resposta de uma instância do cliente"),
        ("retry", "Liberar outra tentativa de uma etapa interrompida"),
        ("budget", "Consultar ou ajustar o orçamento de tokens da tarefa"),
        ("codex", "Executar uma etapa com codex exec após autorização"),
    ):
        p = command(subs, name, help_text)
        p.add_argument("--team", type=Path, required=True, help="equipe salva pela entrevista")
        p.add_argument("--state", type=Path, required=True, help="arquivo de execução fora do projeto")
        if name == "budget":
            p.add_argument("--set", type=int, dest="tokens", help="novo limite total de tokens")
        if name == "start":
            start_options(p)
        if name == "status":
            p.add_argument("--details", action="store_true", help="incluir os relatos e evidências")
        if name in ("dispatch", "codex"):
            brief.options(p)
            p.add_argument("--step", help="ID da etapa pronta, por padrão a primeira")
            p.add_argument(
                "--allow-edit", action="store_true", help="confirmar autorização apenas para o escopo"
            )
        if name == "dispatch":
            dispatch_options(p)
        if name == "report":
            report_options(p)
        if name == "retry":
            retry_options(p)
        if name == "codex":
            codex_options(p)


def start_options(p):
    from .planning import mode_option

    mode_option(p)
    p.add_argument(
        "--reuse-qa", action="store_true", help="permitir retomar o QA do roteiro no modo equilibrado"
    )
    p.add_argument(
        "--adaptive-qa", action="store_true", help="avaliar QA local por critério em mudanças elegíveis"
    )
    policy.options(p)
    p.add_argument("--task", required=True)
    p.add_argument("--accept", action="append", required=True)
    p.add_argument("--risk", choices=("auto", "low", "normal", "high"), default="auto")
    p.add_argument("--scope", action="append", default=[], help="arquivo relativo, repetível")
    p.add_argument("--lean", action="store_true", help="usar autoteste em alteração simples de baixo risco")
    p.add_argument("--parallel", type=int, default=1, help="limite de instâncias simultâneas, de 1 a 3")
    p.add_argument("--limit", type=int, default=4000, help="limite em bytes UTF-8 por contexto")


def dispatch_options(p, *, required=True):
    group = p.add_mutually_exclusive_group(required=required)
    group.add_argument("--agent", help="nome do agente confirmado na sessão")
    group.add_argument("--brief", action="store_true", help="instância genérica com o contexto proposto")


def report_options(p):
    p.add_argument("--model", help="modelo efetivamente usado segundo o cliente")
    source = p.add_mutually_exclusive_group()
    source.add_argument(
        "--usage-file", type=Path, help="contadores individuais exportados pelo cliente em JSON"
    )
    source.add_argument(
        "--usage-session", type=Path, help="JSONL exportado de uma sessão dedicada com ID igual a --instance"
    )
    p.add_argument("--ticket", required=True)
    p.add_argument("--instance", required=True, help="ID da instância que respondeu")
    p.add_argument("--outcome", choices=("passed", "failed", "blocked"), required=True)
    p.add_argument("--summary", required=True)
    p.add_argument("--evidence", action="append", default=[])


def report_counts(a, repo, home):
    if a.usage_session:
        from .efficiency import session_usage

        return session_usage(usage.input_path(a.usage_session, repo, home), a.instance)
    return usage.reported(a.usage_file, repo, home) if a.usage_file else None


def retry_options(p):
    p.add_argument("--step", required=True)
    p.add_argument("--stopped", action="store_true", help="confirmar que a instância já foi parada")


def codex_options(p):
    p.add_argument("--allow-exec", action="store_true", help="autorizar esta chamada ao Codex CLI")
    p.add_argument("--timeout", type=int, default=300, help="prazo em segundos")


@contextmanager
def _transaction(path):
    # O arquivo é substituído atomicamente. Use o diretório estável para o lock.
    import fcntl

    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _advance(a, path, repo, team, *, reply=None):
    op = a.operation
    with _transaction(path):
        state = read_json(path)
        plan, layout = flow.restore(team, state)
        current = snapshot(repo, state["request"]["scope"])
        if op == "budget":
            if not state["request"].get("policy"):
                raise ValueError("Não há política de consumo nesta execução.")
            if a.tokens is not None:
                policy.resize(state, a.tokens)
                write_json(path, state, replace_draft=True)
            return policy.budget_report(state, plan, layout)
        if op == "next":
            from . import next_action

            return next_action.single(flow.status(state, plan, layout, current))
        if op == "status":
            return flow.status(state, plan, layout, current, details=a.details)
        if op == "resume":
            return flow.resume(state, plan, layout, current)
        if reason := flow.stale_reason(state, layout, current):
            raise ValueError(reason + " Preserve as alterações e inicie outra execução.")
        response = {}
        if reply or op == "report":
            if not reply:
                reply = {
                    "counts": a.counts,
                    "actual_model": a.model,
                    "usage_session": bool(getattr(a, "usage_session", None)),
                    "ticket": a.ticket,
                    "instance": a.instance,
                    "result": {"outcome": a.outcome, "summary": a.summary, "evidence": a.evidence},
                }
            key = flow.report(state, layout, current, **reply)
            response.update(recorded=key, outcome=state["steps"][key]["status"])
        elif op == "retry":
            if current != state["snapshot"]:
                raise ValueError(
                    "Há alterações pendentes da instância. Confira o código e inicie outra execução."
                )
            flow.retry(state, a.step, a.stopped)
        elif op in ("dispatch", "codex"):
            response = flow.reserve(
                repo,
                team,
                state,
                plan,
                layout,
                current,
                step=a.step,
                agent=getattr(a, "agent", None),
                brief=getattr(a, "brief", False),
                codex=op == "codex",
                allow_edit=a.allow_edit,
                focus=a.focus,
                store=a.memory,
            )
        else:
            raise ValueError("Operação de execução inválida.")
        write_json(path, state, replace_draft=True)
        if "packet" not in response:
            response.update(flow.status(state, plan, layout, current))
        return response


def state_path(a, repo, home):
    if os.name != "posix":
        raise ValueError("A coordenação local requer um sistema POSIX.")
    path = external(a.state, repo)
    if (
        path == a.team.expanduser().resolve()
        or path.is_relative_to(home.resolve())
        or any(name in path.parts for name in (".agents", ".git", ".codex", ".aws"))
        or any((p / ".seu-bugnaldo-publico.json").exists() for p in path.parents)
    ):
        raise ValueError("Separe a execução da equipe, dos catálogos e das configurações.")
    return path


def start_state(a, repo, home, team):
    request = {
        "task": clean(a.task, 2000),
        "accept": strings(a.accept),
        "risk": a.risk,
        "scope": a.scope,
        "parallel": a.parallel,
        "limit": a.limit,
    }
    if getattr(a, "mode", None):
        request["mode"] = a.mode
    if getattr(a, "adaptive_qa", False):
        request["adaptive_qa"] = True
    if getattr(a, "reuse_qa", False):
        request["reuse_qa"] = True
    if a.lean:
        request["lean"] = True
    config = policy.load(a, repo, home, team)
    return flow.start(repo, team, policy.attach(request, config))


def run(a, repo, home, load_team):
    path = state_path(a, repo, home)
    team = load_team(a, repo, home)
    if a.operation == "start":
        state = start_state(a, repo, home, team)
        plan, layout = flow.restore(team, state)
        write_json(path, state)
        return flow.status(state, plan, layout, state["snapshot"])
    if a.operation == "report":
        a.counts = report_counts(a, repo, home)
    if a.operation in ("codex", "dispatch") and a.memory:
        a.memory = usage.input_path(a.memory, repo, home)
    if a.operation != "codex":
        return _advance(a, path, repo, team)
    if not a.allow_exec or not 1 <= a.timeout <= 3600:
        raise ValueError("Confirme a chamada com --allow-exec e prazo de 1 a 3600 segundos.")
    reservation = _advance(a, path, repo, team)
    reply = execute_reserved(repo, reservation, a.timeout)
    try:
        response = _advance(a, path, repo, load_team(a, repo, home), reply=reply)
    except (OSError, ValueError):
        # Uma mudança concorrente invalida a prova, mas o provedor já consumiu tokens.
        # Guarde só os contadores do próprio ticket em uma tentativa bloqueada.
        if reply["counts"]:
            _preserve_usage(path, reply)
        raise
    response["result"] = reply["result"]
    return response


def execute_reserved(repo, reservation, timeout):
    from . import codex_exec

    try:
        model = reservation.get("routing", {}).get("model")
        options = {"model": model} if model else {}
        result = codex_exec.execute(repo, reservation["packet"], timeout=timeout, **options)
    except ValueError as error:
        result = {"outcome": "blocked", "summary": str(error), "evidence": []}
        if getattr(error, "usage", None):
            result["usage"] = error.usage
    return {
        "ticket": reservation["ticket"],
        "instance": "exec-" + secrets.token_hex(12),
        "result": result,
        "internal": True,
        "counts": result.get("usage"),
    }


def _preserve_usage(path, reply):
    with _transaction(path):
        state = read_json(path)
        if state.get("type") != "bugnaldo-run-v1" or not isinstance(state.get("steps"), dict):
            return
        for row in state["steps"].values():
            if (
                isinstance(row, dict)
                and row.get("ticket") == reply["ticket"]
                and row.get("channel") == "codex-exec"
                and row.get("status") == "running"
            ):
                row.update(
                    status="blocked",
                    instance=reply["instance"],
                    metrics=usage.finish(row, reply["counts"], internal=True),
                    result={
                        "outcome": "blocked",
                        "summary": "O candidato não pôde ser reconferido.",
                        "evidence": [],
                    },
                )
                row.pop("ticket")
                write_json(path, state, replace_draft=True)
                return


def human(data):
    if "action" in data:
        from . import next_action

        return next_action.human(data)
    if "budget" in data:
        policy.human_balance(data["budget"])
        if "forecast" in data:
            policy.human_forecast(data["forecast"])
        if "status" not in data and "packet" not in data:
            return
    if "packet" in data and "routing" in data:
        policy.human_choice(data["routing"])
    for key, reason in data.get("blocked_steps", {}).items():
        print("Pendente ·", key, reason)
    if "next_action" in data:
        print("Retomada ·", data["next_action"])
        print("Etapas já relatadas na revisão válida ·", ", ".join(data["retained"]) or "nenhuma")
    if "packet" in data:
        import json

        if "optimization" in data:
            audit = data["optimization"]
            print("Contexto ·", audit["selection"], "·", audit["reason"])
        print("Reserva para o cliente ·", data["ticket"])
        if "resume_instance" in data:
            print("Instância de QA que pode ser retomada ·", data["resume_instance"])
        print(json.dumps(data["packet"], ensure_ascii=False, separators=(",", ":")))
        return
    labels = {
        "active": "em andamento",
        "reported": "relatos recebidos, confira as evidências",
        "halted": "interrompida",
        "stale": "revisão desatualizada",
    }
    print(f"Execução · {labels[data['status']]} · {data['revision'][:12]}")
    if "lean" in data:
        print("Plano enxuto ·", data["lean"]["reason"])
    if data["stale_reason"]:
        print(data["stale_reason"])
    for row in data["steps"]:
        print(f"  {row['id']} · {row['role']} · {row['responsibility']} · {row['status']}")
        if "result" in row:
            print("    Relato ·", row["result"]["summary"])
            for item in row["result"]["evidence"]:
                print("    Evidência ·", item)
    if data.get("result"):
        print("Relato ·", data["result"]["summary"])
    for key, decision in data.get("routing", {}).items():
        print(" ", key, end=" · ")
        policy.human_choice(decision)
    print("Etapas prontas ·", ", ".join(data["ready"]) or "nenhuma")
