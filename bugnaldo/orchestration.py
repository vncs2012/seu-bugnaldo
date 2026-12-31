"""Coordenação por tarefa. O cliente confirma as instâncias e autorizações."""

import secrets

from . import functional, planning, policy, qa_reuse, usage
from .brief import context as build_context
from .revision import digest, snapshot, validate_scope
from .team import strings
from .workspace import clean


def _plan(team, request):
    if "reuse_qa" in request and (request["reuse_qa"] is not True or not request.get("mode")):
        raise ValueError("Use --reuse-qa com --mode.")
    plan = planning.plan(
        team,
        clean(request["task"], 2000),
        strings(request["accept"]),
        request["risk"],
        mode=request.get("mode"),
        lean=request.get("lean", False),
        scope=request["scope"],
    )
    if plan["blockers"] or not plan["steps"]:
        raise ValueError("Plano incompleto. " + " ".join(plan["blockers"]))
    if not plan["acceptance"]:
        raise ValueError("Informe ao menos um critério.")
    if "scoped-edit" in plan["code_access"].values() and not request["scope"]:
        raise ValueError("A implementação exige --scope com cada arquivo autorizado.")
    if not 1 <= request["parallel"] <= 3 or not 1 <= request["limit"] <= 65536:
        raise ValueError("Use de 1 a 3 instâncias e limite de 1 a 65536 bytes.")
    if request.get("reuse_qa"):
        plan["reuse_qa"] = plan["risk"] == "normal" and plan["adaptive"]["effective"] == "balanced"
    if "adaptive_qa" in request:
        functional.configure(team, request, plan)
    return plan


def schedule(plan):
    """Preparação de QA antes da edição. Conferências independentes após a edição."""
    layout = {}
    barriers = []
    for i, step in enumerate(plan["steps"], 1):
        key = f"s{i}"
        role = step["role"]
        access = plan["code_access"][role]
        layout[key] = {
            "id": key,
            "role": role,
            "responsibility": step["responsibility"],
            "code_access": access,
            "depends_on": barriers,
            "phase": step.get("phase"),
        }
        if step.get("phase") == "conditional":
            layout[key]["depends_on"] = [*barriers, f"s{i-1}"]
        if plan.get("reuse_qa") and step.get("phase") == "validation" and access == "read-only":
            layout[key]["reuse_qa"] = True
        if step.get("phase") == "preparation" or access == "scoped-edit":
            barriers = [key]
    return layout


def _contract(team, request, plan, forecast):
    # Manter o contrato da versão anterior nas execuções sem previsão congelada.
    parts = [team, request, plan]
    if forecast is not None:
        parts.append(forecast)
    return digest(parts)


def start(repo, team, request):
    request["scope"] = validate_scope(repo, request["scope"])
    plan = _plan(team, request)
    from .catalog import current_skill_paths

    prediction = policy.preview(request.get("policy"), plan).get("forecast")
    installed = current_skill_paths(repo)
    return {
        **({"forecast": prediction} if prediction else {}),
        "type": "bugnaldo-run-v1",
        "project": team["project"],
        "request": request,
        "contract": _contract(team, request, plan, prediction),
        "snapshot": snapshot(repo, request["scope"]),
        **({"project_skill": True} if installed else {}),
        "steps": {key: {"status": "pending"} for key in schedule(plan)},
        "history": [],
    }


def checked_result(data):
    outcome = data.get("outcome")
    if outcome not in ("passed", "failed", "blocked"):
        raise ValueError("Resultado inválido.")
    evidence = strings(data.get("evidence", []))
    if len(evidence) > 8 or (outcome == "passed" and not evidence):
        raise ValueError("Use até oito evidências. Um relato positivo exige ao menos uma.")
    return {"outcome": outcome, "summary": clean(data.get("summary")), "evidence": evidence}


def restore(team, state):
    try:
        if state["type"] != "bugnaldo-run-v1" or state["project"] != team["project"]:
            raise ValueError("Execução de outro checkout ou formato.")
        req = state["request"]
        plan = _plan(team, req)
        if _contract(team, req, plan, state.get("forecast")) != state["contract"]:
            raise ValueError("Mudaram a equipe, os vínculos ou o pedido. Inicie uma nova execução.")
        layout = schedule(plan)
        rows = state["steps"]
        snap = state["snapshot"]
        if (
            layout.keys() != rows.keys()
            or not isinstance(state["history"], list)
            or not snap["outside"]
            or not snap["revision"]
        ):
            raise ValueError("Estado incompatível com o plano.")
        for key, row in rows.items():
            phase = row["status"]
            if phase not in ("pending", "running", "passed", "blocked", "failed"):
                raise ValueError("Etapa inválida.")
            if phase != "pending" and any(
                rows[dep]["status"] != "passed" for dep in layout[key]["depends_on"]
            ):
                raise ValueError("Dependência incompleta no estado.")
            if phase == "running":
                if row["revision"] != snap["revision"] or not row["ticket"]:
                    raise ValueError("Reserva inválida.")
            elif phase != "pending":
                if checked_result(row["result"])["outcome"] != phase:
                    raise ValueError("Relato inconsistente.")
                if layout[key]["phase"] != "preparation" and row["revision"] != snap["revision"]:
                    raise ValueError("Relato de outra revisão.")
        for row in state["history"]:
            if row["status"] != "running" and checked_result(row["result"])["outcome"] != row["status"]:
                raise ValueError("Relato inconsistente no histórico.")
        qa_reuse.validate_instances(state, layout)
        functional.validate(state, layout)
        return plan, layout
    except (KeyError, TypeError, AttributeError, IndexError):
        raise ValueError("Formato de execução inválido.") from None


def stale_reason(state, layout, current):
    previous = state["snapshot"]
    if current["outside"] != previous["outside"]:
        return "A base Git ou arquivos fora do escopo mudaram."
    editing = any(
        row["status"] == "running" and layout[k]["code_access"] == "scoped-edit"
        for k, row in state["steps"].items()
    )
    if not editing and previous["revision"] != current["revision"]:
        return "O candidato mudou fora da implementação reservada."
    return None


def _ready(state, layout, plan):
    rows = state["steps"]
    extra = {}
    configured = bool(state["request"].get("policy"))
    if configured:
        extra["budget"] = policy.balance(state)
    if any(row["status"] in ("failed", "blocked") for row in rows.values()):
        return [], extra
    capacity = state["request"]["parallel"] - sum(s["status"] == "running" for s in rows.values())
    ready = []
    for key, step in layout.items():
        if len(ready) >= capacity:
            break
        if rows[key]["status"] != "pending" or any(rows[d]["status"] != "passed" for d in step["depends_on"]):
            continue
        if configured:
            try:
                decision = policy.decide(state, plan, step)
            except ValueError as error:
                extra.setdefault("blocked_steps", {})[key] = str(error)
                continue
            extra.setdefault("routing", {})[key] = decision
        ready.append(key)
    return ready, extra


def status(state, plan, layout, current, details=False):
    rows = state["steps"]
    stale = stale_reason(state, layout, current)
    phase = "active"
    if stale:
        phase = "stale"
    elif any(s["status"] in ("failed", "blocked") for s in rows.values()):
        phase = "halted"
    elif all(s["status"] == "passed" for s in rows.values()):
        phase = "reported"
    steps = []
    ready, extra = _ready(state, layout, plan) if not stale else ([], {})
    if "budget" in extra:
        extra.update(policy.tracking(state, plan, layout, extra["budget"], details=details))
    if not ready and extra.get("blocked_steps") and not any(r["status"] == "running" for r in rows.values()):
        phase = "halted"
    for key, step in layout.items():
        row = rows[key]
        entry = {**step, **plan["agents"][step["role"]], "status": row["status"]}
        for field in ("channel", "instance", "revision"):
            if field in row:
                entry[field] = row[field]
        if "model" in row.get("metrics", {}):
            entry["model"] = row["metrics"]["model"]
        if details and "result" in row:
            entry["result"] = row["result"]
        steps.append(entry)
    return {
        "status": phase,
        "risk": plan["risk"],
        "intent": plan["intent"],
        **({"adaptive": plan["adaptive"]} if "adaptive" in plan else {}),
        **({"lean": plan["lean"]} if "lean" in plan else {}),
        "revision": current["revision"],
        "stale_reason": stale,
        "ready": ready,
        **extra,
        "steps": steps,
        "retried": len(state["history"]),
        "verified": False,
    }


def resume(state, plan, layout, current):
    """Resumo das pendências, sem reconduzir uma etapa nem copiar os relatos."""
    view = status(state, plan, layout, current)
    stale = view["status"] == "stale"
    retained = [] if stale else [s["id"] for s in view["steps"] if s["status"] == "passed"]
    view["steps"] = [s for s in view["steps"] if s["id"] not in retained]
    messages = {
        "stale": "Revise as mudanças e inicie outra execução.",
        "reported": "Confira os relatos e as evidências em run status --details.",
        "halted": "Investigue o bloqueio antes de run retry.",
        "active": "Reserve uma etapa pronta." if view["ready"] else "Aguarde as instâncias em andamento.",
    }
    if view.get("blocked_steps") and not view["ready"]:
        messages["halted"] = "Confira o saldo da tarefa e as reservas de tokens."
    return {**view, "retained": retained, "next_action": messages[view["status"]]}


def reserve(
    repo, team, state, plan, layout, current, *, step, agent, brief, codex, allow_edit, focus=None, store=None
):
    ready, options = _ready(state, layout, plan)
    blocked = options.get("blocked_steps", {})
    if step in blocked or (not ready and blocked):
        raise ValueError(blocked.get(step) or next(iter(blocked.values())))
    if not ready or step and step not in ready:
        raise ValueError("Etapa indisponível. Confira dependências, falhas e vagas em run status.")
    key = step or ready[0]
    info = layout[key]
    role = info["role"]
    profile = plan["agents"][role]
    if info["code_access"] == "scoped-edit" and not allow_edit:
        raise ValueError("Confirme a autorização de edição com --allow-edit após conferir o escopo.")
    if brief or codex:
        if profile["origin"] != "generated":
            raise ValueError(
                "Use o perfil existente via --agent no cliente ou crie uma alternativa em team refine."
            )
        channel = "codex-exec" if codex else "client-brief"
    else:
        if agent != profile["name"]:
            raise ValueError("Confirme o nome exato do agente disponível no cliente.")
        channel = "client-profile"
    single = dict(plan, steps=[info])
    limit = state["request"]["limit"]
    checklist = None
    if info["phase"] == "conditional":
        checklist = plan["acceptance"]
    elif info["phase"] == "validation":
        prep = next(k for k, s in layout.items() if s["phase"] == "preparation" and s["role"] == role)
        checklist = state["steps"][prep]["result"]["evidence"]
    if info["code_access"] == "scoped-edit" and state.get("correction"):
        # O diagnóstico orienta apenas o autor. As instâncias de validação mantêm independência.
        note = "Retrabalho. Confira esta indicação antes de corrigir. " + clean(state["correction"])
        team = dict(
            team,
            roles=[
                dict(item, instructions=[*item["instructions"], note]) if item["id"] == role else item
                for item in team["roles"]
            ],
        )
    context = build_context(
        team, single, role, repo, limit, focus=focus, store=store, checklist=checklist, audit_in_budget=False
    )
    audit = {}
    if focus is True:
        # O diagnóstico fica com o coordenador, fora do texto enviado ao modelo.
        audit["optimization"] = {**context.pop("optimization"), "selection": context.pop("selection")}
    if context["truncated"] or planning._bytes(context) > limit:
        raise ValueError("Contexto incompleto. Revise as fontes e o limite antes de delegar.")
    packet = {k: info[k] for k in ("id", "role", "responsibility", "code_access")}
    packet.update(
        agent=profile["name"], context=context, scope=state["request"]["scope"], revision=current["revision"]
    )
    metrics = {**usage.reserved(packet), **audit}
    if config := state["request"].get("policy"):
        decision = options["routing"][key]
        policy.record(config, metrics, decision)
        audit["routing"] = decision
    ticket = secrets.token_hex(12)
    state["steps"][key] = {
        "status": "running",
        "channel": channel,
        "ticket": ticket,
        "metrics": metrics,
        "revision": current["revision"],
    }
    if not state["history"] and (
        preparation := qa_reuse.compatible_preparation(state, layout, key, state["steps"][key])
    ):
        state["steps"][key]["resume_instance"] = audit["resume_instance"] = preparation["instance"]
    if config:
        audit["budget"] = policy.balance(state)
    return {"packet": packet, "ticket": ticket, "channel": channel, **audit}


def report(
    state,
    layout,
    current,
    *,
    ticket,
    instance,
    result,
    internal=False,
    counts=None,
    actual_model=None,
    usage_session=False,
):
    rows = state["steps"]
    key = next((k for k, r in rows.items() if r.get("ticket") == ticket and r["status"] == "running"), None)
    if not key or (rows[key]["channel"] == "codex-exec") != internal:
        raise ValueError("Reserva inexistente, encerrada ou pertencente a outro executor.")
    instance = clean(instance, 150)
    if not qa_reuse.valid_instance(instance):
        raise ValueError("Use o identificador da instância do cliente.")
    reservation = rows[key]
    preparation = None
    if any(r.get("instance") == instance for r in [*rows.values(), *state["history"]]):
        if not state["history"] and reservation.get("resume_instance") == instance:
            preparation = qa_reuse.compatible_preparation(state, layout, key, reservation)
        if (
            not preparation
            or current != state["snapshot"]
            or reservation["revision"] != current["revision"]
            or preparation["instance"] != instance
            or actual_model != preparation["metrics"]["actual_model"]
            or sum(r.get("instance") == instance for r in rows.values()) != 1
        ):
            raise ValueError(
                "Use uma instância independente ou confirme o modelo do roteiro para a retomada."
            )
    result = checked_result(result)
    if preparation and usage_session:
        counts = qa_reuse.delta(preparation, counts)
    metrics = usage.finish(reservation, counts, internal=internal)
    if usage_session and "usage" in metrics and state["request"].get("reuse_qa"):
        metrics["usage_source"] = "session"
    if actual_model is not None:
        policy.record(state["request"].get("policy", {}), metrics, actual_model=actual_model)
    if layout[key]["code_access"] == "scoped-edit":
        state["snapshot"] = current
    finished = {
        **({"functional": reservation["functional"]} if "functional" in reservation else {}),
        "status": result["outcome"],
        "revision": current["revision"],
        "instance": instance,
        "channel": reservation["channel"],
        "metrics": metrics,
        "result": result,
        **({"resume_instance": instance} if preparation else {}),
    }
    if update := functional.local_result(state, layout, key, finished):
        target, record = update
        if (
            rows[target]["status"] != "pending"
            or record["instance"] == instance
            or any(item.get("instance") == record["instance"] for item in rows.values())
        ):
            raise ValueError("Identidade ou etapa de QA local indisponível.")
        rows[target] = record
    rows[key] = finished
    return key


def retry(state, key, stopped):
    row = state["steps"].get(key)
    if not row or row["status"] not in ("blocked", "failed", "running"):
        raise ValueError("Somente falhas, bloqueios ou reservas interrompidas permitem nova tentativa.")
    if row["status"] == "running" and not stopped:
        raise ValueError("Após parar a instância, confirme com --stopped para invalidar a reserva.")
    if len(state["history"]) >= 32:
        raise ValueError("Limite de tentativas atingido. Revise o plano.")
    for active in state["steps"].values():
        if active["status"] == "running":
            active.pop("resume_instance", None)
    state["history"].append({"id": key, **{k: v for k, v in row.items() if k != "ticket"}})
    state["steps"][key] = {"status": "pending"}
