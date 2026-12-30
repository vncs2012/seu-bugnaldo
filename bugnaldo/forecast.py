"""Previsão local de tokens por etapa a partir de agregados de execução."""

_HISTORY_KEY = ("agent", "role", "model", "risk")
_COUNTERS = ("passed", "failed", "reworked", "measured", "tokens")
_MIN_MEASURED_SOURCES = 8
_MAX_LIMIT = 2**63 - 1


def _history_index(history):
    index = {}
    for row in history or ():
        if not isinstance(row, dict):
            continue
        key = tuple(row.get(field) for field in _HISTORY_KEY)
        if all(isinstance(value, str) and value for value in key):
            index[key] = None if key in index else row
    return index


def _nonnegative_integer(value):
    return type(value) is int and value >= 0


def _ceil_div(numerator, denominator):
    return (numerator + denominator - 1) // denominator


def _apply_history(step, row):
    if row is None:
        return "duplicate-history"

    values = [row.get(field) for field in _COUNTERS]
    if not all(_nonnegative_integer(value) for value in values):
        return "invalid-history"
    passed, failed, reworked, measured, tokens = values
    attempts = passed + failed + reworked
    if measured > attempts or (measured == 0 and tokens != 0):
        return "invalid-history"

    step.update(measured=measured, attempts=attempts)
    sources = row.get("measured_sources")
    p80 = row.get("p80")
    if sources is None:
        return "incomplete-history"
    if not _nonnegative_integer(sources) or sources > measured:
        return "invalid-history"
    if p80 is not None and (not _nonnegative_integer(p80) or p80 > tokens):
        return "invalid-history"

    step.update(measured_sources=sources, p80=p80)
    if sources < _MIN_MEASURED_SOURCES:
        return "insufficient-sources"
    if 4 * measured < 3 * attempts:
        return "low-coverage"
    if p80 is None:
        return "incomplete-history"

    expected_tokens = _ceil_div(tokens, measured)
    reference = max(expected_tokens, p80, step["reserve"])
    retry_tokens = _ceil_div(reference * (failed + reworked), attempts)
    step.update(
        source="history",
        expected_tokens=expected_tokens,
        retry_tokens=retry_tokens,
        suggested_budget=reference + retry_tokens,
    )
    return "sufficient-history"


def predict(plan: dict, choices: list[dict], history: list[dict] | None, limit: int | None = None) -> dict:
    """Estima as etapas nas rotas recebidas e compara a soma das provisões ao limite."""
    if limit is not None and (type(limit) is not int or not 0 < limit <= _MAX_LIMIT):
        raise ValueError("O limite deve ser um inteiro positivo de até 2**63 - 1.")
    if len(plan["steps"]) != len(choices):
        raise ValueError("Informe uma rota para cada etapa do plano.")

    history_by_key = _history_index(history)
    steps = []
    for number, (spec, choice) in enumerate(zip(plan["steps"], choices, strict=True), start=1):
        role = spec["role"]
        if role != choice.get("role"):
            raise ValueError("As rotas devem seguir a ordem dos papéis do plano.")
        reserve = choice.get("reserve")
        if type(reserve) is not int or not 0 < reserve <= _MAX_LIMIT:
            raise ValueError("A reserva deve ser um inteiro positivo de até 2**63 - 1.")
        model = choice.get("model")
        if model is not None and (not isinstance(model, str) or not model):
            raise ValueError("A rota deve identificar um modelo válido.")
        step = dict(
            step=f"s{number}",
            role=role,
            model=model,
            reserve=reserve,
            source="catalog",
            reason="no-model" if model is None else "no-history",
            measured_sources=0,
            measured=0,
            attempts=0,
            p80=None,
            expected_tokens=reserve,
            retry_tokens=0,
            suggested_budget=reserve,
        )
        agent = plan["agents"][role]["name"]
        key = (agent, role, model, plan["risk"])
        if model is not None and key in history_by_key:
            step["reason"] = _apply_history(step, history_by_key[key])
        steps.append(step)

    suggested_budget = sum(step["suggested_budget"] for step in steps)
    return {
        "expected_tokens": sum(step["expected_tokens"] for step in steps),
        "retry_tokens": sum(step["retry_tokens"] for step in steps),
        "suggested_budget": suggested_budget,
        "historical_steps": sum(step["source"] == "history" for step in steps),
        "total_steps": len(steps),
        "exceeds_limit": limit is not None and suggested_budget > limit,
        "steps": steps,
    }
