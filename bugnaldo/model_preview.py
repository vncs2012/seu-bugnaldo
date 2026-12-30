"""Prévia de roteamento da equipe para uma política candidata."""

from collections import Counter
from decimal import Decimal, localcontext
from itertools import groupby

from . import planning, policy

_RISKS = {"low": "baixo", "normal": "normal", "high": "alto"}
_PREFERENCES = {"economic": "economia", "balanced": "equilíbrio", "quality": "qualidade"}
_GAPS = {"no_coverage": "sem cobertura", "insufficient_budget": "saldo insuficiente"}
_ROLE_SAMPLE = 4


def _choice(config, role, agent, risk, remaining):
    try:
        selected = policy.select(config, risk, role, agent, remaining=remaining)
    except ValueError:
        # Um modelo que aparece sem o limite confirma que a lacuna é de saldo.
        reason = "no_coverage"
        if remaining is not None:
            try:
                policy.select(config, risk, role, agent)
            except ValueError:
                pass
            else:
                reason = "insufficient_budget"
        selected = {"model": None, "reserve": 0, "reason": reason}
    return {"role": role, "risk": risk, **{key: selected[key] for key in ("model", "reserve", "reason")}}


def _illustration(team, config, risk):
    """Soma as reservas de um plano ilustrativo, incluindo as duas etapas de QA."""
    plan = planning.plan(team, "Corrigir um cálculo", ["Resultado conferido"], risk)
    if plan["blockers"]:
        return None
    try:
        return policy.preview(config, plan)
    except ValueError:
        return None


def estimate(team, config, risk):
    example = _illustration(team, config, risk)
    return example["planned_reservations"] if example else None


def compare(step, team, catalog):
    """Uma tarefa fixa permite comparar escolhas antes de definir o orçamento."""
    prices = {m["id"]: max(map(Decimal, m["rates"])) for m in catalog["models"] if "rates" in m}
    estimates = {}
    for preference in _PREFERENCES:
        example = _illustration(team, {"models": catalog["models"], "preference": preference}, "normal")
        if not example:
            step["context"] += " Sem cobertura completa para comparar uma correção de risco normal."
            return
        routes = example["routing"]
        cost = None
        if all(item["model"] in prices for item in routes):
            with localcontext() as ctx:
                ctx.prec = 50
                cost = sum(prices[item["model"]] * item["reserve"] for item in routes) / 1_000_000
                cost = format(cost, "f")
        estimates[preference] = {"reserve": example["planned_reservations"], "reference_cost": cost}
    step["context"] += (
        " Exemplo de correção de risco normal antes do limite. O custo de referência usa a maior "
        "tarifa de cada modelo sobre os tokens reservados."
    )
    step["comparison"] = estimates


def budget_hint(step, team, catalog, preference, signals):
    risk = "high" if signals else "normal"
    config = {"models": catalog["models"], "preference": preference}
    total = estimate(team, config, risk)
    level = _RISKS[risk]
    if total is None or total > 2**63 - 1:
        step["context"] += f" Não há estimativa completa para uma correção de risco {level}."
        return
    reason = (
        f"Uma correção de exemplo com risco {level} soma {total} tokens em reservas, "
        "sem retrabalho. O consumo real pode variar."
    )
    if "token_budget" in catalog:
        step["context"] += " " + reason
    else:
        step["options"].insert(
            0, {"value": str(total), "label": str(total), "reason": "Usa a soma das reservas do exemplo."}
        )
        step["recommendation"] = {"value": str(total), "reason": reason}


def preview(team, config) -> dict:
    """Simula a primeira chamada de cada papel sob o limite inicial da tarefa."""
    limit = config.get("token_budget")
    roles = team["roles"]
    choices = [
        _choice(config, role["id"], role.get("agent"), risk, limit) for role in roles for risk in _RISKS
    ]
    independent = _choice(config, "reviewer", "independent-review", "high", None)
    choices.append(dict(independent, independent=True))

    gaps = Counter(choice["reason"] for choice in choices if choice["model"] is None)
    warnings = [
        f"{label.capitalize()} em {gaps[reason]} de {len(choices)} cenários."
        for reason, label in _GAPS.items()
        if gaps[reason]
    ]
    if limit is not None:
        for risk in ("normal", "high"):
            total = estimate(team, config, risk)
            if total and total > limit:
                warnings.append(
                    f"Uma correção de exemplo com risco {_RISKS[risk]} soma {total} tokens em reservas, acima do limite de {limit}."
                )
    unpriced = sorted(model["id"] for model in config["models"] if not model.get("rates"))
    if unpriced:
        names = ", ".join(unpriced[:3])
        extra = f" e mais {len(unpriced) - 3}" if len(unpriced) > 3 else ""
        warnings.append(f"Tarifas ausentes para {len(unpriced)} modelo(s) ({names}{extra}).")
    return {
        "preference": config["preference"],
        "token_budget": limit,
        "choices": choices,
        "warnings": warnings,
    }


def _short_choice(choice):
    if choice["model"] is None:
        return choice["reason"]
    return [choice["model"], choice["reserve"]]


def compact(data) -> dict:
    """Representa até quatro papéis mais o parecer, com contagens do time."""
    roles = {}
    independent = None
    counts = {risk: {"selected": 0, "no_coverage": 0, "insufficient_budget": 0} for risk in _RISKS}
    for choice in data["choices"]:
        role, risk = choice["role"], choice["risk"]
        if choice.get("independent"):
            independent = {"risk": risk, "choice": _short_choice(choice)}
            continue
        reason = "selected" if choice["model"] is not None else choice["reason"]
        counts[risk][reason] += 1
        roles.setdefault(role, {})[risk] = _short_choice(choice)
    return {
        **data,
        "choices": [{"role": role, **risks} for role, risks in list(roles.items())[:_ROLE_SAMPLE]],
        "independent_review": independent,
        "role_count": len(roles),
        "omitted_roles": max(0, len(roles) - _ROLE_SAMPLE),
        "risk_counts": counts,
    }


def human(data) -> None:
    limit = data["token_budget"]
    print(f"Prévia de modelos · prioridade de {_PREFERENCES[data['preference']]}")
    if limit is None:
        print("Orçamento por tarefa sem limite configurado.")
    else:
        print(f"Orçamento por tarefa de {limit} tokens. A prévia usa o saldo inicial para cada papel.")
    for (role, independent), choices in groupby(
        data["choices"], key=lambda choice: (choice["role"], choice.get("independent", False))
    ):
        segments = []
        for choice in choices:
            if choice["model"] is None:
                summary = _GAPS[choice["reason"]]
            else:
                summary = f"{choice['model']} ({choice['reserve']} tokens)"
            segments.append(f"risco {_RISKS[choice['risk']]} · {summary}")
        title = "Parecer independente (fora do orçamento da tarefa)" if independent else role
        print(f"  {title} — " + " | ".join(segments))
    for warning in data["warnings"]:
        print(f"  Atenção · {warning}")
