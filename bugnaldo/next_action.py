"""Próxima decisão do coordenador, sem consumir uma vaga ou mostrar relatos."""

_MESSAGES = {
    "dispatch": "Confira as autorizações antes de reservar uma etapa pronta.",
    "budget": "Confira o saldo e as reservas bloqueadas.",
    "failure": "Revise a falha antes de autorizar uma nova tentativa.",
    "wait": "Aguarde as instâncias ou dependências pendentes.",
    "stale": "Confira a revisão e os conflitos antes de continuar.",
    "review": "Confira os relatos e as evidências da revisão atual.",
    "batch_review": "Confira a revisão do lote e a situação da integração.",
}


def _result(view, action, ready):
    return {
        "action": action,
        "message": _MESSAGES[action],
        "status": view["status"],
        "ready": ready,
        "verified": False,
    }


def single(view):
    rows = {step["id"]: step for step in view["steps"]}
    ready = []
    for key in view["ready"]:
        item = {name: rows[key][name] for name in ("id", "role", "code_access", "name", "origin")}
        if choice := view.get("routing", {}).get(key):
            item["routing"] = choice
        ready.append(item)
    action = {"reported": "review", "stale": "stale"}.get(view["status"], "wait")
    if ready:
        action = "dispatch"
    elif view["status"] == "halted":
        action = "budget" if view.get("blocked_steps") else "failure"
    result = _result(view, action, ready)
    for field in ("blocked_steps", "budget", "forecast", "stale_reason"):
        if view.get(field):
            result[field] = view[field]
    result["running"] = [key for key, row in rows.items() if row["status"] == "running"]
    result["failed"] = [key for key, row in rows.items() if row["status"] in ("failed", "blocked")]
    return result


def batch(view):
    rows = {task["id"]: task for task in view["tasks"]}
    ready = [
        {k: rows[key][k] for k in ("id", "step", "role", "code_access", "routing") if k in rows[key]}
        for key in view["ready"]
    ]
    blocked = {
        key: "stale" if row["status"] == "stale" else "budget" if row.get("blocked_steps") else "failure"
        for key, row in rows.items()
        if row["status"] in ("stale", "blocked")
    }
    if ready:
        action = "dispatch"
    elif view["status"] == "reported":
        action = "batch_review"
    else:
        action = next(
            (reason for reason in ("stale", "failure", "budget") if reason in blocked.values()), "wait"
        )
    return dict(_result(view, action, ready), blocked=blocked, running=view["running"])


def human(data):
    print(data["message"])
    for row in data["ready"]:
        print(
            " ",
            row["id"],
            row.get("step", ""),
            row["role"],
            row["code_access"],
            row.get("routing", {}).get("model", ""),
        )
    if data["running"]:
        print("Em execução ·", ", ".join(data["running"]))
    for key in data.get("failed", []):
        print("Revisar ·", key)
    for key, reason in data.get("blocked", {}).items():
        print(key, "·", _MESSAGES[reason])
    for key, reason in data.get("blocked_steps", {}).items():
        print(key, "·", reason)
    if data.get("stale_reason"):
        print(data["stale_reason"])
