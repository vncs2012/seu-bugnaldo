"""Interface curta para coordenar etapas sem iniciar processos de IA."""

import json
import re
from copy import deepcopy
from pathlib import Path

from . import brief, next_action, planning, run_cli
from .revision import digest, snapshot, validate_scope
from .workspace import read_json


def add_parser(actions, command):
    for name, help_text in (
        ("orchestrate", "Criar execução e, opcionalmente, reservar uma etapa"),
        ("advance", "Registrar um relato e, opcionalmente, reservar a próxima etapa"),
    ):
        p = command(actions, name, help_text)
        p.add_argument("--team", type=Path, required=True)
        p.add_argument("--state", type=Path, required=True)
        if name == "orchestrate":
            run_cli.start_options(p)
            p.add_argument(
                "--direct",
                action="store_true",
                help="permitir ao coordenador assumir uma única implementação econômica elegível",
            )
        else:
            run_cli.report_options(p)
            from . import tester

            tester.options(p)
            p.add_argument(
                "--chain", action="store_true", help="encerrar esta tarefa e iniciar outra independente"
            )
            p.add_argument("--chain-state", type=Path, help="novo estado da próxima tarefa")
            p.add_argument("--chain-task", help="objetivo da próxima tarefa")
            p.add_argument(
                "--chain-accept", action="append", default=[], help="critério de aceite, repetível"
            )
            p.add_argument(
                "--chain-scope", action="append", default=[], help="arquivo da próxima tarefa, repetível"
            )
            p.add_argument("--chain-risk", choices=("auto", "low", "normal", "high"))
            p.add_argument("--chain-lean", action="store_true", help="usar autoteste em alteração simples")
            p.add_argument("--chain-parallel", type=int, help="instâncias simultâneas, de 1 a 3")
            p.add_argument("--chain-limit", type=int, help="limite em bytes por contexto")
            p.add_argument("--chain-policy", type=Path, help="catálogo de modelos para a próxima tarefa")
            p.add_argument("--chain-history", type=Path, help="histórico aprovado para a próxima tarefa")
            p.add_argument("--chain-auto-budget", action="store_true", help="usar previsão como teto")
            p.add_argument("--chain-token-budget", type=int, help="teto de tokens da próxima tarefa")
            p.add_argument("--chain-reserve-tokens", type=int, help="reserva fixa por chamada")
        p.add_argument("--reserve", action="store_true", help="reservar se houver uma etapa pronta")
        run_cli.dispatch_options(p, required=False)
        brief.options(p)
        p.add_argument("--step", help="ID da etapa a reservar")
        p.add_argument(
            "--allow-edit", action="store_true", help="autorizar escrita no escopo da nova reserva"
        )
        p.add_argument("--file", action="append", default=[], help="anexar arquivo do escopo, repetível")
        p.add_argument("--since", help="commit base completo já conhecido pelo destinatário de --file")
        p.add_argument("--known-sources", help="identificador das fontes já conhecidas pela mesma instância")
        p.add_argument("--compact", action="store_true", help="resposta JSON sem diagnóstico detalhado")
        p.add_argument("--worker-brief", action="store_true", help="reduzir o pacote de uma reserva genérica")


def _prepare(a, repo, state, reservation):
    packet = reservation["packet"]
    context = packet["context"]
    if context.get("sources"):
        source_id = digest([state["project"], packet["role"], packet["agent"], context["sources"]])
        reservation["sources_id"] = source_id
        if a.known_sources == source_id:
            context.pop("sources")
            context["reuse_sources"] = source_id
    if a.file:
        from . import delta

        if not set(a.file).issubset(packet["scope"]):
            raise ValueError("Anexe somente arquivos autorizados no escopo da tarefa.")
        bundle = delta.collect(repo, a.file, a.since)
        if bundle.get("error"):
            raise ValueError(bundle["error"])
        if any("error" in entry for entry in bundle["files"]):
            raise ValueError("Falha ao coletar arquivo autorizado. Confira caminhos e conteúdo.")
        if bundle["truncated"]:
            raise ValueError("A coleta foi truncada. Reduza a seleção antes de delegar.")
        context["files"] = bundle["files"]
        if snapshot(repo, packet["scope"])["revision"] != packet["revision"]:
            raise ValueError("O checkout mudou durante a coleta. Confira a revisão antes de reservar.")
    if (
        getattr(a, "execution_mode", None)
        and packet["role"] == "tester"
        and packet["code_access"] == "read-only"
    ):
        # A leitura do diff é automática. Comandos só vêm do argumento explícito.
        if not getattr(a, "tester_plan", False):
            a.commands = []
        from . import tester

        tester.prepare(a, repo, state, packet)
    elif getattr(a, "tester_plan", False):
        from . import tester

        tester.prepare(a, repo, state, packet)
    size = planning._bytes(context)
    if size > state["request"]["limit"]:
        raise ValueError("O contexto com arquivos excede --limit. Reduza a seleção ou use run dispatch.")
    metrics = state["steps"][packet["id"]]["metrics"]
    metrics.update(context_bytes=size, packet_bytes=planning._bytes(packet))


def run(a, repo, home, load_team):
    from . import fast_flow

    chain_values = (
        (
            a.chain_state,
            a.chain_task,
            a.chain_accept,
            a.chain_scope,
            a.chain_risk,
            a.chain_lean,
            a.chain_parallel,
            a.chain_limit,
            a.chain_policy,
            a.chain_history,
            a.chain_auto_budget,
            a.chain_token_budget,
            a.chain_reserve_tokens,
        )
        if a.command == "advance"
        else (None, None, [], [])
    )
    if getattr(a, "direct", False) and not (
        a.mode in ("auto", "economic") and a.reserve and a.allow_edit and a.brief
    ):
        raise ValueError("Use --direct com --mode auto ou economic, --reserve, --brief e --allow-edit.")
    chain_requested = bool(getattr(a, "chain", False))
    if not chain_requested and any(chain_values):
        raise ValueError("Use --chain para informar uma próxima tarefa.")
    if chain_requested:
        if a.tester_plan:
            raise ValueError("Não combine --chain com --tester-plan.")
        if a.reserve:
            raise ValueError("Não combine --chain com --reserve; a próxima tarefa começa sem reserva.")
        if not (a.chain_state and a.chain_task and a.chain_accept and a.chain_scope):
            raise ValueError("Use --chain-state, --chain-task, --chain-scope e ao menos um --chain-accept.")
        if any((a.agent, a.brief, a.step, a.allow_edit, a.file, a.since, a.focus, a.memory, a.known_sources)):
            raise ValueError("Não combine --chain com opções de reserva ou delegação.")
        if a.outcome != "passed":
            raise ValueError("Só um relato passed pode encerrar a tarefa antes do encadeamento.")

    if a.reserve:
        if not (a.agent or a.brief):
            raise ValueError("Use --reserve com --agent ou --brief.")
    elif any(
        (
            a.agent is not None,
            a.brief,
            a.step is not None,
            a.allow_edit,
            a.file,
            a.focus is not None,
            a.memory,
            a.known_sources is not None,
        )
    ):
        raise ValueError("Use --reserve para informar opções de delegação.")
    if a.since is not None and not a.file:
        raise ValueError("Use --since com --file.")
    if a.known_sources is not None and not re.fullmatch("[a-f0-9]{64}", a.known_sources):
        raise ValueError("Informe o sources_id completo da reserva anterior.")
    if not chain_requested:
        return fast_flow.run(a, repo, home, load_team, prepare=_prepare)

    team = load_team(a, repo, home)
    old_path = run_cli.state_path(a, repo, home)
    start = _chain_start_args(a)
    next_path = run_cli.state_path(start, repo, home)
    if old_path == next_path:
        raise ValueError("Use --chain-state diferente do estado que será encerrado.")
    if next_path.exists() or next_path.is_symlink():
        raise ValueError("O estado da próxima tarefa já existe. Escolha outro --chain-state.")
    new_scope = validate_scope(repo, start.scope)
    old_state = read_json(old_path)
    try:
        from . import orchestration as flow

        flow.restore(team, old_state)
        old_scope = old_state["request"]["scope"]
        start.mode = old_state["request"].get("mode")
    except (KeyError, TypeError):
        raise ValueError("Formato de execução inválido.") from None
    if set(old_scope) & set(new_scope):
        raise ValueError("As tarefas encadeadas precisam ter escopos sem sobreposição no mesmo repositório.")
    # Prepare both sides before recording the final report so invalid new-task input
    # cannot leave the existing ticket closed without a usable next state.
    next_state = run_cli.start_state(start, repo, home, team)
    previous_policy = _policy_core(old_state.get("request", {}).get("policy"))
    next_policy = _policy_core(next_state.get("request", {}).get("policy"))
    if previous_policy is not None and next_policy != previous_policy:
        raise ValueError(
            "A próxima tarefa não pode descartar a política ou o orçamento atual. Repita-os com as opções "
            "--chain-policy, --chain-history, --chain-auto-budget, --chain-token-budget e --chain-reserve-tokens."
        )
    _require_final_report(a, repo, home, team, old_path)

    result = fast_flow.run(a, repo, home, load_team, prepare=_prepare)
    try:
        started = fast_flow.run(start, repo, home, load_team, prepare=_prepare)
    except (OSError, ValueError) as error:
        # fast_flow has already committed the report. Returning it prevents callers
        # from retrying the closed ticket after a failure while writing the new state.
        result["chain_error"] = (
            "Não foi possível gravar o estado da próxima tarefa. O relato atual já foi salvo."
            if isinstance(error, OSError)
            else str(error)
        )
        if "decision" in result:
            result["decision"] = {"action": "stop", "reason": "chain_error"}
        return result
    result["chain"] = {"state": str(next_path), "next": started["next"]["action"]}
    return result


def _chain_start_args(a):
    """Build the ordinary orchestrate input for the independent next task."""
    from argparse import Namespace

    return Namespace(
        command="orchestrate",
        repo=a.repo,
        team=a.team,
        state=a.chain_state,
        task=a.chain_task,
        accept=a.chain_accept,
        risk=a.chain_risk or "auto",
        scope=a.chain_scope,
        lean=a.chain_lean,
        parallel=a.chain_parallel or 1,
        limit=a.chain_limit or 4000,
        policy=a.chain_policy,
        history=a.chain_history,
        auto_budget=a.chain_auto_budget,
        token_budget=a.chain_token_budget,
        reserve_tokens=a.chain_reserve_tokens,
        reserve=False,
        agent=None,
        brief=False,
        step=None,
        allow_edit=False,
        file=[],
        since=None,
        known_sources=None,
        focus=None,
        memory=None,
        tester_plan=False,
    )


def _policy_core(config):
    if not config:
        return None
    return {key: value for key, value in config.items() if key != "session"}


def _require_final_report(a, repo, home, team, path):
    """Require this report to be the only unfinished step before closing a task."""
    from . import orchestration as flow

    with run_cli._transaction(path):
        state = read_json(path)
    plan, layout = flow.restore(team, state)
    current = snapshot(repo, state["request"]["scope"])
    if reason := flow.stale_reason(state, layout, current):
        raise ValueError(reason + " Preserve as alterações e inicie outra execução.")
    key = next((k for k, row in state["steps"].items() if row.get("ticket") == a.ticket), None)
    if key is None or state["steps"][key]["status"] != "running":
        raise ValueError("Reserva inexistente ou encerrada.")
    if any(k != key and row["status"] != "passed" for k, row in state["steps"].items()):
        raise ValueError("Conclua todas as outras etapas e gates antes de encadear uma tarefa.")
    clone = deepcopy(state)
    counts = None
    if a.usage_file or a.usage_session:
        counts = run_cli.report_counts(a, repo, home)
    flow.report(
        clone,
        layout,
        current,
        ticket=a.ticket,
        instance=a.instance,
        result={"outcome": a.outcome, "summary": a.summary, "evidence": a.evidence},
        counts=counts,
        actual_model=a.model,
        usage_session=bool(getattr(a, "usage_session", None)),
    )
    if any(row["status"] != "passed" for row in clone["steps"].values()):
        raise ValueError("O relato não encerra todos os gates desta tarefa.")


def compact(data):
    result = dict(data)
    result["next"] = {
        key: value for key, value in data["next"].items() if key != "message" and value not in ([], {})
    }
    if data.get("reservation"):
        result["reservation"] = {
            key: value for key, value in data["reservation"].items() if key != "optimization"
        }
    return result


def human(data):
    if data.get("chain_error"):
        print("Próxima execução não iniciada ·", data["chain_error"])
    if data.get("chain"):
        print("Próxima execução ·", data["chain"]["state"], data["chain"]["next"])
    if data.get("measurement"):
        print("Tokens da tentativa ·", data["measurement"]["total_tokens"])
    if data.get("recorded"):
        print("Relato registrado ·", data["recorded"])
    if data.get("reservation_error"):
        print("Reserva recusada ·", data["reservation_error"])
    if reservation := data.get("reservation"):
        print("Reserva ·", reservation["packet"]["id"], "· ticket do coordenador", reservation["ticket"])
        print(json.dumps(reservation["packet"], ensure_ascii=False, separators=(",", ":")))
        if reservation.get("resume_instance"):
            print("QA disponível para retomada ·", reservation["resume_instance"])
        if reservation.get("routing"):
            print("Roteamento ·", reservation["routing"])
    next_action.human(data["next"])
