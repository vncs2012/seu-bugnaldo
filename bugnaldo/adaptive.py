"""Escolha de profundidade de planejamento a partir do risco e do escopo."""

from . import planning

_MODES = {"auto", "economic", "balanced", "rigorous"}


def choose(team, task, accept, risk="auto", scope=None, mode="auto"):
    """Retorna o modo efetivo, aplicando os limites já usados por ``planning``.

    ``auto`` escolhe o plano econômico somente quando o próprio planejador
    autoriza lean. Sinais de alto risco sempre selecionam rigoroso; escopo
    amplo ou sensível impede lean e mantém pelo menos o modo equilibrado.
    """
    if not isinstance(mode, str) or mode not in _MODES:
        raise ValueError("Modo inválido. Use auto, economic, balanced ou rigorous.")

    # A primeira chamada deixa planning classificar o risco do pedido, inclusive
    # quando um sinal de alto risco se sobrepõe ao risco informado.
    baseline = planning.plan(team, task, accept, risk, scope=scope)
    effective_risk = baseline["risk"]

    scope_broad = scope is not None and len(scope) > 2
    scope_sensitive = planning.sensitive_scope(scope or [])
    task_text = " ".join([task, *accept]) if isinstance(task, str) and isinstance(accept, list) else ""
    task_sensitive = bool(planning._LEAN_SENSITIVE.search(planning._normalized(task_text)))

    if scope_broad or scope_sensitive or task_sensitive:
        if effective_risk == "low":
            effective_risk = "normal"

    can_consider_lean = mode in ("auto", "economic")
    lean_plan = None
    if can_consider_lean and effective_risk == "low":
        lean_plan = planning.plan(team, task, accept, effective_risk, scope=scope, lean=True)
    lean_applied = bool(lean_plan and lean_plan.get("lean", {}).get("applied"))

    if effective_risk == "high":
        effective = "rigorous"
        lean_applied = False
        reason = "O risco efetivo é alto e o modo rigoroso preserva QA funcional e revisão independente."
    elif mode == "rigorous" or team["mode"] == "rigorous":
        effective = "rigorous"
        reason = "O modo rigoroso mantém as conferências profundas previstas no planejamento."
    elif mode == "balanced":
        effective = "balanced"
        reason = "O modo equilibrado mantém os papéis e as conferências definidos pelo planejamento."
    elif lean_applied:
        effective = "economic"
        reason = "O plano enxuto passou pelas salvaguardas de escopo, aceite e papéis obrigatórios."
    else:
        effective = "balanced"
        if scope_broad or scope_sensitive or task_sensitive:
            reason = "O escopo amplo ou sensível impede lean e mantém as conferências do modo equilibrado."
        elif mode == "economic":
            reason = (
                "O plano enxuto não passou pelas salvaguardas existentes. As conferências são preservadas."
            )
        else:
            reason = "Não há condições para o plano enxuto. Foi escolhido o modo equilibrado."

    return {
        "requested": mode,
        "effective": effective,
        "reason": reason,
        "lean": bool(lean_applied),
        "risk": effective_risk,
    }
