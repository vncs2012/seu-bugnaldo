"""Orçamento de tokens por tarefa, com reservas por tentativa."""

from .telemetry import validate_usage

_OUTCOMES = ("passed", "blocked", "failed", "interrupted")


def _attempts(state):
    history, steps = state.get("history"), state.get("steps")
    if not isinstance(history, list) or not isinstance(steps, dict):
        raise ValueError("Estado de execução incompleto.")
    for row in history:
        yield row, False
    for row in steps.values():
        if not isinstance(row, dict):
            raise ValueError("Etapa inválida no orçamento.")
        if row.get("status") != "pending":
            yield row, row.get("status") == "running"


def summary(state: dict, limit: int | None) -> dict:
    """Mostra a medição e o valor comprometido pelo orçamento da tarefa."""
    if limit is not None and (type(limit) is not int or limit <= 0):
        raise ValueError("Use um limite positivo de tokens.")

    spent = reserved = unmeasured = unreserved = 0
    for row, running in _attempts(state):
        if not isinstance(row, dict) or row.get("status") not in (*_OUTCOMES, "running"):
            raise ValueError("Tentativa inválida no orçamento.")
        metrics = row.get("metrics", {})
        if not isinstance(metrics, dict):
            raise ValueError("Métricas inválidas no orçamento.")
        reserve = metrics.get("reserve")
        if reserve is not None and (type(reserve) is not int or reserve <= 0):
            raise ValueError("Reserva de tokens inválida no estado.")

        counts = validate_usage(metrics.get("usage")) or {}
        measured = counts.get("input_tokens", 0) + counts.get("output_tokens", 0)
        complete = "input_tokens" in counts and "output_tokens" in counts
        spent += measured

        if running:
            reserved += reserve or 0
            unreserved += reserve is None
        elif not complete:
            unmeasured += 1
            unreserved += reserve is None
            # A medição parcial já conta em spent. Preserve o saldo da provisão.
            reserved += max(0, (reserve or 0) - measured)

    committed = spent + reserved
    remaining = None if limit is None else max(0, limit - committed)
    overrun = 0 if limit is None else max(0, committed - limit)
    if limit is None:
        status = "unlimited"
    elif overrun:
        status = "overrun"
    elif remaining == 0:
        status = "exhausted"
    elif unreserved:
        status = "unknown"
    else:
        status = "available"
    return {
        "limit": limit,
        "spent": spent,
        "reserved": reserved,
        "remaining": remaining,
        "overrun": overrun,
        "unmeasured": unmeasured,
        "unreserved": unreserved,
        "status": status,
    }


def available(state: dict, limit: int | None) -> int | None:
    """Retorna o saldo para novas chamadas ou None quando não há limite."""
    data = summary(state, limit)
    if data["status"] in ("overrun", "exhausted"):
        raise ValueError("Orçamento de tokens esgotado.")
    if data["status"] == "unknown":
        raise ValueError("Orçamento de tokens indisponível. Há tentativa sem medição completa nem reserva.")
    return data["remaining"]


def require(state: dict, limit: int | None, reserve: int) -> None:
    """Confere se uma nova chamada pode comprometer a reserva informada."""
    if type(reserve) is not int or reserve <= 0:
        raise ValueError("Use uma reserva positiva de tokens.")
    remaining = available(state, limit)
    if remaining is not None and reserve > remaining:
        raise ValueError(f"A reserva de {reserve} tokens excede o saldo de {remaining} tokens.")
