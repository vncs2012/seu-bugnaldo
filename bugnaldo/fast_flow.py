"""Comandos raiz compactos para iniciar uma execução e avançar um relato."""

from __future__ import annotations

import copy

from . import next_action, orchestration as flow, run_cli, usage
from .revision import snapshot
from .workspace import read_json, write_json


def _reserve(a, repo, team, state, plan, layout, current, *, prepare):
    reservation = flow.reserve(
        repo,
        team,
        state,
        plan,
        layout,
        current,
        step=getattr(a, "step", None),
        agent=getattr(a, "agent", None),
        brief=getattr(a, "brief", False),
        codex=False,
        allow_edit=getattr(a, "allow_edit", False),
        focus=getattr(a, "focus", None),
        store=getattr(a, "memory", None),
    )
    if prepare is not None:
        enriched = prepare(a, repo, state, reservation)
        if isinstance(enriched, dict):
            reservation = enriched
    return reservation


def _advance_result(a, repo, home, team, state, plan, layout, current, *, recorded, prepare):
    reservation = None
    reservation_error = None
    view = flow.status(state, plan, layout, current)
    suggested = next_action.single(view)
    if getattr(a, "reserve", False) and suggested["action"] == "dispatch":
        base = copy.deepcopy(state)
        try:
            if getattr(a, "memory", None):
                a.memory = usage.input_path(a.memory, repo, home)
            a.conditional_qa = plan.get("adaptive", {}).get("qa") == "conditional"
            a.review_risk = plan["risk"]
            a.execution_mode = plan.get("adaptive", {}).get("effective")
            reservation = _reserve(a, repo, team, state, plan, layout, current, prepare=prepare)
        except (ValueError, OSError) as error:
            # reserve() and prepare() can mutate the candidate before reporting a block.
            # Keep a valid report while dropping every partial reservation change.
            state.clear()
            state.update(base)
            reservation_error = (
                str(error)
                if isinstance(error, ValueError)
                else "Não foi possível preparar os arquivos da reserva."
            )
        else:
            suggested = next_action.single(flow.status(state, plan, layout, current))
    result = {"next": suggested, "reservation": reservation, "risk": plan["risk"]}
    if "lean" in plan:
        result["lean"] = plan["lean"]
    if recorded is not None:
        result["recorded"] = recorded
    if reservation_error is not None:
        result["reservation_error"] = reservation_error
    if "adaptive" in plan:
        from .dispatch_hint import direct_eligible, hint

        result["adaptive"] = plan["adaptive"]
        result["decision"] = hint(result, plan["adaptive"]["effective"])
        if plan["adaptive"].get("qa") == "conditional":
            local = any(s.get("channel") == "local-qa" for s in state["steps"].values())
            proof = next((s["functional"] for s in state["steps"].values() if "functional" in s), None)
            result["decision"]["qa"] = "local" if local else proof["status"] if proof else "independent"
        if getattr(a, "direct", False) and direct_eligible(result, team, plan, state):
            result["decision"].update(action="direct", self_test=True)
    return result


def run(a, repo, home, load_team, prepare=None):
    """Run ``orchestrate`` or ``advance`` and optionally reserve the next step.

    ``prepare`` runs while the state directory lock is held and before the state
    file is replaced. It can enrich the mutable state and reservation in place,
    or return a replacement reservation dictionary.
    """
    path = run_cli.state_path(a, repo, home)
    team = load_team(a, repo, home)

    if a.command == "orchestrate":
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with run_cli._transaction(path):
            if path.exists() or path.is_symlink():
                raise ValueError("A saída já existe. Escolha outro arquivo ou avance a execução salva.")
            state = run_cli.start_state(a, repo, home, team)
            plan, layout = flow.restore(team, state)
            current = state["snapshot"]
            result = _advance_result(
                a, repo, home, team, state, plan, layout, current, recorded=None, prepare=prepare
            )
            write_json(path, state)
            return result

    if a.command != "advance":
        raise ValueError("Comando de execução rápida inválido.")

    with run_cli._transaction(path):
        state = read_json(path)
        plan, layout = flow.restore(team, state)
        current = snapshot(repo, state["request"]["scope"])
        if reason := flow.stale_reason(state, layout, current):
            raise ValueError(reason + " Preserve as alterações e inicie outra execução.")

        counts = getattr(a, "counts", None)
        if counts is None and (getattr(a, "usage_file", None) or getattr(a, "usage_session", None)):
            counts = run_cli.report_counts(a, repo, home)
        recorded = flow.report(
            state,
            layout,
            current,
            ticket=a.ticket,
            instance=a.instance,
            result={
                "outcome": a.outcome,
                "summary": a.summary,
                "evidence": getattr(a, "evidence", []),
            },
            counts=counts,
            actual_model=getattr(a, "model", None),
            usage_session=bool(getattr(a, "usage_session", None)),
        )
        result = _advance_result(
            a, repo, home, team, state, plan, layout, current, recorded=recorded, prepare=prepare
        )
        if counts is not None:
            measured = usage._attempt_row(state["steps"][recorded])
            result["measurement"] = {
                key: measured[key]
                for key in ("role", "input_tokens", "cached_input_tokens", "output_tokens", "total_tokens")
            }
        write_json(path, state, replace_draft=True)
        return result
