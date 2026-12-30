"""Política local opcional. O coordenador decide fora do contexto dos agentes."""

import secrets
from pathlib import Path

from . import budget, forecast, forecast_progress, routing, usage
from .planning import _bytes
from .team import SLUG
from .workspace import read_json

identifier = usage._model_id


def options(p):
    p.add_argument("--policy", type=Path, help="substituir os modelos da equipe por um catálogo externo")
    p.add_argument(
        "--history", type=Path, help="histórico aprovado para escolher modelos e prever o orçamento"
    )
    p.add_argument(
        "--auto-budget",
        action="store_true",
        help="usar a previsão de --history como limite apenas em tarefas sem teto",
    )
    p.add_argument("--token-budget", type=int, help="limite de tokens por tarefa")
    p.add_argument("--reserve-tokens", type=int, help="reserva fixa por chamada sem catálogo")


def positive(value):
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise ValueError("Orçamentos e reservas devem ser inteiros positivos.")
    return value


def _model(item):
    if not isinstance(item, dict) or item.keys() - {"id", "tier", "roles", "reserve", "rates"}:
        raise ValueError("Modelo inválido. Informe id, tier, reserve e, opcionalmente, roles e rates.")
    tier = item.get("tier")
    roles = item.get("roles", [])
    if type(tier) is not int or tier not in (1, 2, 3):
        raise ValueError("O nível tier do modelo deve ser 1, 2 ou 3.")
    if (
        not isinstance(roles, list)
        or len(roles) > 64
        or any(not isinstance(r, str) or not SLUG.fullmatch(r) for r in roles)
        or len(set(roles)) != len(roles)
    ):
        raise ValueError("Confira os papéis autorizados para o modelo.")
    row = {
        "id": identifier(item.get("id")),
        "tier": tier,
        "roles": roles,
        "reserve": positive(item.get("reserve")),
    }
    if "rates" in item:
        if not isinstance(item["rates"], list) or not usage._rates(item["rates"]):
            raise ValueError("Use rates com três preços em texto decimal por milhão.")
        row["rates"] = item["rates"]
    return row


def catalog(raw):
    """Normaliza uma lista autorizada. Não aceita histórico ou estado de execução."""
    if not isinstance(raw, dict) or raw.keys() - {"models", "token_budget", "preference"}:
        raise ValueError("Catálogo inválido. Confira models, token_budget e preference.")
    models = raw.get("models")
    if not isinstance(models, list) or not 1 <= len(models) <= 64:
        raise ValueError("Informe de 1 a 64 modelos em models.")
    config = {"models": [_model(item) for item in models]}
    if len({m["id"] for m in config["models"]}) != len(models):
        raise ValueError("Há identificadores de modelo duplicados.")
    if "token_budget" in raw:
        config["token_budget"] = positive(raw["token_budget"])
    if "preference" in raw:
        if raw["preference"] not in ("economic", "balanced", "quality"):
            raise ValueError("Escolha economic, balanced ou quality para os modelos.")
        config["preference"] = raw["preference"]
    if _bytes(config) > 96 * 1024:
        raise ValueError("Reduza o catálogo de modelos para até 96 KiB.")
    return config


def load(args, repo, home, team):
    config = dict(team.get("model_policy", {}))
    if args.policy:
        override = catalog(read_json(usage.input_path(args.policy, repo, home)))
        # Trocar o catálogo de uma tarefa não remove um teto já definido.
        if "token_budget" in config:
            override.setdefault("token_budget", config["token_budget"])
        config = override
    if config:
        if args.reserve_tokens is not None:
            raise ValueError("Com um catálogo, defina a reserva em cada modelo.")
        if args.history:
            from . import learning

            config["history"] = learning.load(
                usage.input_path(args.history, repo, home), team, config["models"]
            )
    elif args.history:
        raise ValueError("Use --history com modelos da equipe ou --policy.")
    elif args.reserve_tokens is not None:
        config["reserve"] = positive(args.reserve_tokens)
    if args.auto_budget:
        if not args.history:
            raise ValueError("Use --auto-budget com --history para prever o limite por tarefa.")
        config["auto_budget"] = True
    if args.token_budget is not None:
        config["token_budget"] = positive(args.token_budget)
    if "token_budget" in config and not ("models" in config or "reserve" in config):
        raise ValueError("Defina --reserve-tokens ou use um catálogo com --policy.")
    if _bytes(config) > 96 * 1024:
        raise ValueError("Reduza o catálogo ou os agregados de histórico para até 96 KiB.")
    return config


def attach(request, config):
    if config:
        request["policy"] = dict(config, session=secrets.token_hex(16))
    return request


def for_task(config, task):
    if "token_budget" not in task:
        return config
    if not config:
        raise ValueError("Um orçamento por tarefa exige --policy ou --reserve-tokens.")
    return dict(config, token_budget=positive(task["token_budget"]))


def select(config, risk, role, agent, retry=False, remaining=None, previous=None):
    if not config.get("models"):
        return {"reserve": positive(config.get("reserve")), "reason": "fixed"}
    return routing.choose(
        config["models"],
        role=role,
        agent=agent,
        risk=risk,
        retry=retry,
        previous=previous,
        history=config.get("history", []),
        preference=config.get("preference", "balanced"),
        remaining=remaining,
    )


def review_choice(config, risks):
    risk = max(risks, key=("low", "normal", "high").index)
    return {"risk": risk, **select(config, risk, "reviewer", "independent-review")}


def preview(config, plan):
    if not config:
        return {}
    limit = config.get("token_budget")
    choices = []
    for step in plan["steps"]:
        role = step["role"]
        choice = select(config, plan["risk"], role, plan["agents"][role]["name"], remaining=limit)
        choices.append({"role": role, **choice})
    total = sum(c["reserve"] for c in choices)
    extra = {}
    if "history" in config and choices:
        prediction = forecast.predict(plan, choices, config["history"], limit)
        source = "configured" if limit is not None else "unlimited"
        if config.get("auto_budget") and limit is None:
            limit = positive(prediction["suggested_budget"])
            source = "forecast"
        extra["forecast"] = dict(prediction, initial_limit=limit, limit_source=source)
    return {
        **extra,
        "routing": choices,
        "token_budget": limit,
        "planned_reservations": total,
        "tight_budget": limit is not None and total > limit,
    }


def compact_plan(data):
    """Mantém o plano e os avisos sem repetir a previsão de cada chamada."""
    if "tasks" in data:
        return dict(data, tasks=[compact_plan(task) for task in data["tasks"]])
    if "forecast" not in data:
        return data
    return dict(data, forecast={key: value for key, value in data["forecast"].items() if key != "steps"})


def limit(state):
    initial = state["request"]["policy"].get("token_budget")
    prediction = state.get("forecast")
    if prediction and prediction["limit_source"] == "forecast":
        initial = prediction["initial_limit"]
    return state.get("budget_override", initial)


def balance(state):
    return budget.summary(state, limit(state))


def resize(state, tokens):
    if not state["request"].get("policy"):
        raise ValueError("A execução foi iniciada sem política ou reservas de tokens.")
    if any(row["status"] == "running" for row in state["steps"].values()):
        raise ValueError("Aguarde as chamadas ativas antes de ajustar o orçamento.")
    if all(row["status"] == "passed" for row in state["steps"].values()):
        raise ValueError("A tarefa já foi concluída.")
    state["budget_override"] = positive(tokens)


def _choice(state, plan, spec, remaining):
    role = spec["role"]
    prior = next((item for item in reversed(state["history"]) if item["id"] == spec["id"]), None)
    metrics = prior.get("metrics", {}) if prior else {}
    previous = metrics.get("actual_model") or metrics.get("model")
    return select(
        state["request"]["policy"],
        plan["risk"],
        role,
        plan["agents"][role]["name"],
        prior is not None,
        remaining,
        previous,
    )


def decide(state, plan, spec):
    remaining = budget.available(state, limit(state))
    choice = _choice(state, plan, spec, remaining)
    budget.require(state, limit(state), choice["reserve"])
    return choice


def _pending(state, plan, layout, remaining):
    """Usa o saldo atual e a escalada de repetição sem reescrever a previsão inicial."""
    initial = state["forecast"]
    choices = []
    for row in initial["steps"]:
        key = row["step"]
        if state["steps"][key]["status"] != "pending":
            choices.append(row)
            continue
        try:
            choice = _choice(state, plan, layout[key], remaining)
        except ValueError:
            # Se nenhuma reserva couber, estimar a necessidade sem liberar a chamada.
            choice = _choice(state, plan, layout[key], None)
        choices.append({"role": row["role"], **choice})
    if all(c["model"] == row["model"] for c, row in zip(choices, initial["steps"], strict=True)):
        return initial
    updated = forecast.predict(plan, choices, state["request"]["policy"]["history"])
    return dict(initial, steps=updated["steps"])


def tracking(state, plan, layout, funds, *, details=False):
    initial = state.get("forecast")
    if not initial:
        return {}
    projected = _pending(state, plan, layout, funds["remaining"])
    current = forecast_progress.progress(state, projected, funds)
    result = {k: v for k, v in initial.items() if details or k != "steps"}
    if details and projected is not initial:
        result["revised_steps"] = [
            row
            for row, old in zip(projected["steps"], initial["steps"], strict=True)
            if row["model"] != old["model"]
        ]
    return {"forecast": dict(result, progress=current)}


def budget_report(state, plan, layout):
    funds = balance(state)
    return {"budget": funds, **tracking(state, plan, layout, funds, details=True)}


def record(config, metrics, choice=None, actual_model=None):
    """Guarda o preço da tentativa. Uma divergência nunca herda o preço de outro modelo."""
    if choice:
        metrics["reserve"] = choice["reserve"]
        metrics["reason"] = choice["reason"]
        if "model" in choice:
            metrics["model"] = identifier(choice["model"])
    if actual_model is not None:
        metrics["actual_model"] = identifier(actual_model)
    model = metrics.get("actual_model") or metrics.get("model")
    if not model:
        return
    metrics.pop("rates", None)
    for item in config.get("models", []):
        if item["id"] == model and "rates" in item:
            metrics["rates"] = item["rates"]
            break


def human_choice(choice):
    print(
        "Modelo ·",
        choice.get("model", "do cliente"),
        "· reserva",
        choice["reserve"],
        "tokens ·",
        choice["reason"],
    )


def human_balance(info):
    print(
        "Tokens · medidos",
        info["spent"],
        "· reservados",
        info["reserved"],
        "· saldo",
        info["remaining"] if info["remaining"] is not None else "sem limite",
        "· excesso",
        info["overrun"],
    )


def human_forecast(prediction):
    print(
        f"Previsão · {prediction['expected_tokens']} tokens · orçamento sugerido "
        f"{prediction['suggested_budget']} · margem para novas tentativas {prediction['retry_tokens']} "
        f"· histórico em {prediction['historical_steps']}/{prediction['total_steps']} etapas"
    )
    if prediction["limit_source"] == "forecast":
        print("  Limite inicial pela previsão ·", prediction["initial_limit"])
    elif prediction["exceeds_limit"]:
        print("  A previsão supera o limite inicial de", prediction["initial_limit"], "tokens.")
    for row in prediction.get("steps", []):
        source = (
            f"histórico de {row['measured_sources']} fontes · P80 {row['p80']}"
            if row["source"] == "history"
            else "reserva do catálogo · " + _fallback(row["reason"])
        )
        print(
            f"  {row['step']} · {row['role']} · {row['model']} · {source} · sugestão {row['suggested_budget']}"
        )
    for row in prediction.get("revised_steps", []):
        print(f"  Agora · {row['step']} · {row['model']} · sugestão {row['suggested_budget']}")
    if progress := prediction.get("progress"):
        print("  Total projetado ·", progress["projected_tokens"])
        if progress["projected_shortfall"]:
            print("  Faltam", progress["projected_shortfall"], "tokens para cobrir a projeção.")
        if progress["actual_tokens"] is not None:
            print(
                "  Total medido ·",
                progress["actual_tokens"],
                "· diferença da previsão",
                progress["delta_tokens"],
            )


def _fallback(reason):
    return {
        "insufficient-sources": "menos de oito fontes medidas",
        "low-coverage": "menos de 75% de cobertura",
        "no-history": "sem histórico comparável",
    }.get(reason, "dados insuficientes")
