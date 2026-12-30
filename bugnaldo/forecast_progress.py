"""Compara a previsão inicial com os compromissos e o consumo da tarefa."""


def progress(state: dict, prediction: dict, balance: dict) -> dict:
    """Aceita as etapas do estado persistido ou da visão de status."""
    steps = state["steps"]
    if isinstance(steps, list):
        steps = {row["id"]: row for row in steps}

    pending = sum(
        row["suggested_budget"] for row in prediction["steps"] if steps[row["step"]]["status"] == "pending"
    )
    projected = balance["spent"] + balance["reserved"] + pending
    limit = balance["limit"]
    complete = balance["unmeasured"] == 0 and all(row["status"] == "passed" for row in steps.values())
    actual = balance["spent"] if complete else None

    return {
        "projected_tokens": projected,
        "pending_tokens": pending,
        "projected_shortfall": None if limit is None else max(0, projected - limit),
        **_deviation(prediction, actual),
    }


def _deviation(prediction, actual):
    return {
        "actual_tokens": actual,
        "delta_tokens": None if actual is None else actual - prediction["expected_tokens"],
        "budget_delta": None if actual is None else actual - prediction["suggested_budget"],
    }


def comparison(state, totals):
    """Nos relatórios de consumo, expor apenas os totais numéricos da previsão."""
    if "forecast" not in state:
        return {}
    prediction = state["forecast"]
    fields = ("expected_tokens", "suggested_budget")
    if not isinstance(prediction, dict) or any(
        type(prediction.get(field)) is not int or prediction[field] < 0 for field in fields
    ):
        raise ValueError("Totais de previsão inválidos.")
    completed = all(row["status"] == "passed" for row in state["steps"].values())
    actual = totals["total_tokens"] if completed else None
    return {"forecast": {**{k: prediction[k] for k in fields}, **_deviation(prediction, actual)}}


def human_comparison(data):
    if info := data.get("forecast"):
        delta = info["delta_tokens"]
        print(
            "  Previsão ·",
            info["expected_tokens"],
            "· orçamento sugerido ·",
            info["suggested_budget"],
            "· diferença medida ·",
            delta if delta is not None else "indisponível",
        )
