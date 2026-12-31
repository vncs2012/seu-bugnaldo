"""Entrevista adaptativa para terminal e conversa assistida, sem rede."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from . import model_interview, model_preview, vocabulary
from .model_setup import ModelSetup
from .planning import _SENSITIVE_PATH, plan
from .team import AGENT, HINTS, agents, compose, note_path
from .workspace import SECRET, clean, external, project_id, read_json, write_json

QUESTIONS = {
    "business": "Quem usa o projeto e para quê?",
    "rules": "O que não pode quebrar e como verificar? Separe regras com | ou diga nenhuma.",
    "knowledge": "Qual nota .md ou .txt os agentes podem consultar? Informe o caminho relativo ou diga nenhuma.",
    "readers": "Quais papéis podem consultar a nota? Use desenvolvimento, testes, revisão ou QA.",
    "reuse": "Como você quer montar a equipe?",
    "bindings": "Quais perfis quer vincular? Use papel=nome, por exemplo dev=meu-backend,qa=meu-qa.",
    "mode": "Quanto de validação você quer nas tarefas do dia a dia?",
    "required": "Quem deve participar de toda tarefa? Use desenvolvimento, testes, revisão, QA ou nenhum.",
}
REUSE = {
    "complete": ("Completar", "Reaproveita perfis compatíveis e propõe os que faltam."),
    "only": ("Só existentes", "Reaproveita perfis compatíveis e deixa as lacunas visíveis."),
    "independent": ("Independente", "Propõe perfis novos para todos os papéis."),
    "choose": ("Escolher vínculos", "Vincula os perfis escolhidos e propõe os demais."),
}
MODES = {
    "economic": ("Econômico", "Concentra a conferência independente nas necessidades da tarefa."),
    "balanced": ("Equilibrado", "Amplia a validação conforme a área e o risco da tarefa."),
    "rigorous": ("Rigoroso", "Inclui QA funcional mais vezes e revisão em mudanças de maior alcance."),
}
ROLE_LABELS = {"dev": "Desenvolvimento", "tester": "Testes", "reviewer": "Revisão", "qa": "QA"}
OPTIONAL = {"knowledge": "sem nota", "rules": "sem regras", "required": "sem papeis obrigatorios"}
STEP_LABELS = {
    "business": "Objetivo do projeto",
    "rules": "Regras de negócio",
    "knowledge": "Nota de referência",
    "readers": "Leitura da nota",
    "vocabulary": "Expressões confirmadas",
    "reuse": "Composição da equipe",
    "bindings": "Vínculos com perfis",
    "mode": "Modo de validação",
    "required": "Papéis obrigatórios",
    "models": "Modelos autorizados",
    "preference": "Prioridade dos modelos",
    "budget": "Orçamento de tokens",
    "confirm_models": "Confirmação da política de modelos",
}
SENSITIVE_RESPONSE = (
    "Descreva a regra com exemplos fictícios. Para material sensível, use o canal autorizado "
    "do projeto e cite aqui apenas uma nota sanitizada."
)


def _fold(value):
    folded = unicodedata.normalize("NFKD", value.casefold().strip().rstrip("."))
    return "".join(c for c in folded if not unicodedata.combining(c))


def _split(value, separator=","):
    return [clean(item) for item in value.split(separator)] if value != "-" else []


def _role(value):
    normalized = _fold(value)
    aliases = {
        "desenvolvimento": "dev",
        "desenvolvedor": "dev",
        "teste": "tester",
        "testes": "tester",
        "revisao": "reviewer",
        "revisor": "reviewer",
        "qualidade": "qa",
        "qa funcional": "qa",
    }
    role = aliases.get(normalized, normalized)
    if role not in ROLE_LABELS:
        raise ValueError(
            "Escolha entre desenvolvimento (dev), testes (tester), revisão (reviewer) e QA (qa)."
        )
    return role


def _validate(key, answer):
    if key in model_interview.KEYS:
        return model_interview.validate(key, answer)
    if key not in QUESTIONS:
        raise ValueError("Resposta desconhecida. Consulte as perguntas da entrevista.")
    if isinstance(answer, str) and SECRET.search(answer):
        raise ValueError(SENSITIVE_RESPONSE)
    value = clean(answer)
    normalized = _fold(value)
    if key in OPTIONAL and normalized in ("-", "nenhum", "nenhuma", OPTIONAL[key]):
        return "-"
    if key in ("readers", "required"):
        return ",".join(_role(item) for item in re.split(r"[,;]|\s+e\s+", value, flags=re.IGNORECASE))
    if key == "bindings":
        bindings = {}
        for pair in _split(value):
            raw_role, _, name = pair.partition("=")
            role, name = _role(raw_role), name.strip()
            if not AGENT.fullmatch(name) or role in bindings or name in bindings.values():
                raise ValueError("Use perfis distintos em cada vínculo. Exemplo dev=meu-backend,qa=meu-qa.")
            bindings[role] = name
        if not bindings:
            raise ValueError("Escolha ao menos um vínculo.")
        return ",".join(f"{role}={name}" for role, name in bindings.items())
    if key in ("reuse", "mode"):
        choices = REUSE if key == "reuse" else MODES
        aliases = {_fold(label): code for code, (label, _) in choices.items()}
        if key == "reuse":
            aliases.update(
                {
                    "so os existentes": "only",
                    "somente existentes": "only",
                    "apenas existentes": "only",
                    "novo": "independent",
                    "vincular": "choose",
                    "escolher": "choose",
                }
            )
        value = aliases.get(normalized, normalized)
        if value not in choices:
            raise ValueError(
                "Escolha entre " + ", ".join(label.lower() for label, _ in choices.values()) + "."
            )
    if key == "rules" and len(_split(value, "|")) > 64:
        raise ValueError("Informe até 64 regras.")
    return value


def _note(repo, value):
    if any(_SENSITIVE_PATH.search(part) for part in Path(value).parts):
        raise ValueError(SENSITIVE_RESPONSE)
    return note_path(repo, value)


def _bindings(answers):
    return dict(pair.split("=", 1) for pair in _split(answers.get("bindings", "-")))


def _config(a):
    config = {
        "business": a["business"],
        "rules": _split(a["rules"], "|"),
        "mode": a["mode"],
        "required": _split(a["required"]),
        "reuse": a["reuse"],
    }
    if a["reuse"] == "choose":
        config["bindings"] = _bindings(a)
    if a["knowledge"] != "-":
        config["knowledge"] = [{"path": a["knowledge"], "roles": _split(a["readers"])}]
    if "vocabulary" in a:
        config["vocabulary"] = a["vocabulary"]
    return config


def _preview(team, pool, answers):
    roles = []
    bindings = _bindings(answers) if team["reuse"] == "choose" else {}
    for role in team["roles"]:
        name = role["agent"]
        profile = pool.get(name, {})
        reason = role["reason"]
        binding = "confirmed" if role["id"] in bindings else None
        if profile and team["reuse"] in ("complete", "only"):
            label = re.sub("[-_.]", " ", name.lower())
            pattern = rf"\b(?:{HINTS[role['capabilities'][0]]})\b"
            evidence = "nome" if re.search(pattern, label) else "descrição"
            reason = (
                f"A capacidade de {ROLE_LABELS[role['id']].lower()} foi inferida pelo {evidence} do perfil."
            )
            binding = "inferred"
        roles.append(
            {
                "id": role["id"],
                "agent": name,
                "origin": role["origin"],
                "source": profile.get("source"),
                "binding": binding,
                "reason": reason,
                "available": role["available"],
            }
        )
    return {
        "policy": team["reuse"],
        "provisional": "reuse" not in answers or (team["reuse"] == "choose" and "bindings" not in answers),
        "roles": roles,
    }


def _note_candidates(docs, answers):
    text = " ".join(answers.get(key, "") for key in ("business", "rules"))
    terms = set(re.findall(r"[a-z]{4,}", _fold(text))) - {
        "como",
        "cada",
        "para",
        "pela",
        "sobre",
        "regras",
        "projeto",
    }
    return [doc for doc in docs if terms.intersection(re.findall(r"[a-z]{4,}", _fold(Path(doc).stem)))][:3]


def _recommend(step, choices, value, reason):
    step["recommendation"] = {"value": value, "reason": reason}
    step["options"] = [
        {"value": key, "label": label, "reason": detail} for key, (label, detail) in choices.items()
    ]


def _next(answers, observed, matching, signals, notes):
    for key, question in QUESTIONS.items():
        if key in answers or (key == "bindings" and answers.get("reuse") != "choose"):
            continue
        if key == "readers" and answers.get("knowledge") == "-":
            continue
        step = {"key": key, "question": question}
        if key == "business" and observed["stack"]:
            step["context"] = f"A inspeção reconheceu {', '.join(observed['stack'][:5])}."
        elif key == "rules" and observed["tests"]:
            step["context"] = (
                "Há indícios de testes. Dê um exemplo que ajude a verificar cada regra importante."
            )
        elif key == "knowledge":
            if notes:
                step["context"] = (
                    "Os nomes de " + ", ".join(notes) + " coincidem com termos das suas respostas. "
                    "Confirme se algum desses documentos explica as regras."
                )
            elif observed["docs"]:
                step["context"] = "A inspeção encontrou " + ", ".join(observed["docs"]) + "."
            else:
                step["context"] = (
                    "A inspeção não encontrou uma nota candidata. Você pode indicar outro caminho."
                )
        elif key == "readers":
            step["context"] = (
                f"Limite a leitura de {answers['knowledge']} aos papéis que precisam da referência. "
                "Pense em quem implementa a regra e em quem verifica seu cumprimento."
            )
        elif key == "reuse":
            matched = sum(role["origin"] == "existing" for role in matching["roles"])
            if matched:
                reason = (
                    f"Há {matched} de {len(matching['roles'])} papéis com perfil compatível sugerido. "
                    "Confira as atribuições e a disponibilidade no cliente."
                )
                _recommend(step, REUSE, "complete", reason)
            else:
                _recommend(
                    step, REUSE, "independent", "Nenhum perfil compatível foi identificado pelos metadados."
                )
        elif key == "bindings":
            candidates = [
                f"{role['id']}={role['agent']}" for role in matching["roles"] if role["origin"] == "existing"
            ]
            if candidates:
                step["context"] = (
                    "Os metadados sugerem " + ", ".join(candidates) + ". Confirme antes de vincular."
                )
            elif observed["agents"]:
                step["context"] = "Perfis locais identificados · " + ", ".join(observed["agents"]) + "."
            else:
                step["context"] = (
                    "Nenhum perfil local identificado. Use /corrigir reuse=independente para voltar."
                )
        elif key == "mode":
            if signals:
                reason = f"O objetivo ou as regras citam {', '.join(signals)}. Confirme se o risco se aplica."
                _recommend(step, MODES, "rigorous", reason)
            else:
                reason = "O modo ajusta o número de verificações conforme a área e o risco de cada tarefa."
                if answers["rules"] == "-":
                    reason = "Ainda não há regras registradas. Avalie o risco em cada tarefa."
                _recommend(step, MODES, "balanced", reason)
        elif key == "required":
            step["context"] = (
                "Considere QA ou revisão se a conferência também for indispensável nas tarefas de baixo risco."
                if signals
                else "O planejamento escolhe os papéis da tarefa quando não há participação fixa."
            )
        return step
    return None


def _status(repo, resources, pool, observed, docs, answers, draft):
    default = compose(repo, {}, resources, observed["stack"])
    matching = _preview(default, pool, {})
    policy = answers.get("reuse", "complete")
    proposed = default
    if policy != "complete":
        config = {"reuse": policy}
        if policy == "choose":
            config["bindings"] = _bindings(answers)
        proposed = compose(repo, config, resources, observed["stack"])
    preview = _preview(proposed, pool, answers)
    rules = _split(answers.get("rules", "-"), "|")
    signals = plan(default, answers.get("business", "Projeto de software"), rules)["risk_signals"]
    notes = _note_candidates(docs, answers)
    step = _next(answers, observed, matching, signals, notes)
    gaps = []
    if "business" not in answers:
        gaps.append("Confirme quem usa o projeto e o objetivo.")
    if not rules:
        gaps.append("Sem regras de negócio registradas.")
    if not observed["tests"]:
        gaps.append("Nenhum teste sugerido pela inspeção. Confirme como verificar mudanças.")
    if answers.get("knowledge") in (None, "-"):
        gaps.append("Sem nota de referência confirmada.")
    elif "readers" not in answers:
        gaps.append("Falta indicar quem pode consultar a nota.")
    gaps.extend(
        f"Falta um perfil elegível para {r['id']}." for r in preview["roles"] if r["origin"] == "missing"
    )
    if step:
        next_steps = ["Responda à próxima pergunta."]
        if draft:
            next_steps.append("Use --resume com o rascunho para continuar ou corrigir respostas.")
    else:
        next_steps = [
            "Confira as atribuições e a disponibilidade dos perfis no cliente.",
            "Com a proposta salva, confira os arquivos previstos com team preview em um catálogo de laboratório.",
        ]
    return {
        "observed": observed,
        "inferred": {"risk_signals": signals, "note_candidates": notes},
        "confirmed": list(answers),
        "preview": preview,
        "gaps": gaps,
        "next": step,
        "next_steps": next_steps,
        "saved_draft": bool(draft),
        "delivery": "local",
    }


def show_question(status):
    question = status["next"]
    if question["key"] in ("reuse", "bindings"):
        preview = status["preview"]
        print("Prévia da equipe" + (" · provisória" if preview["provisional"] else ""))
        for role in preview["roles"]:
            origin = {"existing": "existente", "generated": "proposto", "missing": "pendente"}[role["origin"]]
            source = {"personal": "pessoal", "project": "projeto"}.get(role["source"])
            detail = f"{origin}, origem {source}" if source else origin
            print(
                f"  {ROLE_LABELS[role['id']]} · {role['agent'] or 'sem perfil'} · {detail} · {role['reason']}"
            )
    if "model_preview" in status:
        model_preview.human(status["model_preview"])
    if context := question.get("context"):
        print(context)
    if recommendation := question.get("recommendation"):
        label = next(o["label"] for o in question["options"] if o["value"] == recommendation["value"])
        print(f"Sugestão · {label}. {recommendation['reason']}")
    for option in question.get("options", []):
        detail = option["reason"]
        if comparison := question.get("comparison", {}).get(option["value"]):
            cost = comparison["reference_cost"]
            price = f"custo de referência {cost}" if cost is not None else "custo indisponível"
            detail += f" Exemplo com {comparison['reserve']} tokens, {price}."
        print(f"  {option['label']} · {detail}")


def _terminal_help():
    print("/ajuda · Mostra os comandos da entrevista.")
    print("/resumo · Mostra o andamento da entrevista e o estado do rascunho.")
    print("/sugestao · Registra a recomendação exibida para a pergunta atual, quando houver.")
    print("/corrigir chave=valor · Revê uma resposta. Consulte as chaves em /resumo.")
    print("/corrigir vocabulary=linha:expressão · Autoriza o reuso local após a nota e os leitores.")
    print("/pausa · Interrompe a entrevista. Para retomar, use o mesmo --draft com --resume.")


def _terminal_summary(status):
    confirmed = [f"{STEP_LABELS[key]} ({key})" for key in status["confirmed"]]
    print("Etapas respondidas · " + (", ".join(confirmed) or "nenhuma"))
    key = status["next"]["key"]
    print(f"Etapa atual · {STEP_LABELS[key]} ({key})")
    print("Rascunho salvo." if status["saved_draft"] else "Respostas nesta sessão. Use --draft para salvar.")


def guided(
    repo: Path,
    info: dict,
    resources: list[dict],
    *,
    draft: Path | None,
    resume: bool,
    updates: list[str],
    interactive: bool,
    models: dict | None = None,
    existing: dict | None = None,
) -> tuple[dict, dict | None]:
    identity = project_id(repo)
    answers = {}
    setup = ModelSetup(models, existing, answers)
    repaired = migrated = False
    if draft:
        draft = external(draft, repo)
    if resume:
        if not draft:
            raise ValueError("Use --draft com --resume.")
        state = read_json(draft)
        if state.get("project") != identity or not isinstance(state.get("answers"), dict):
            raise ValueError("Use o rascunho deste checkout.")
        saved = state["answers"]
        answers.update({k: _validate(k, v) for k, v in saved.items() if k != "vocabulary"})
        if "vocabulary" in saved:
            if existing is not None or answers.get("knowledge", "-") == "-" or "readers" not in answers:
                raise ValueError("O vocabulário exige uma nota e seus leitores confirmados.")
            source = {"path": Path(answers["knowledge"]).as_posix(), "roles": _split(answers["readers"])}
            answers["vocabulary"] = vocabulary.validate(saved["vocabulary"], [source])
        setup.restore(state, models)
        migrated = setup.draft(identity) != state
        if answers.get("knowledge", "-") != "-":
            try:
                _note(repo, answers["knowledge"])
            except (ValueError, OSError):
                answers.pop("knowledge")
                answers.pop("vocabulary", None)
                answers.pop("readers", None)
                answers.pop("confirm_models", None)
                repaired = True
    elif draft and draft.exists():
        raise ValueError("O rascunho já existe. Use --resume ou outro caminho.")

    def record(assignment):
        key, sep, value = assignment.partition("=")
        if not sep:
            raise ValueError("Informe a resposta como chave=valor.")
        if key == "vocabulary" and existing is None:
            if value.strip() == "-":
                answers.pop(key, None)
            else:
                if answers.get("knowledge", "-") == "-" or "readers" not in answers:
                    raise ValueError("Confirme primeiro a nota e seus leitores.")
                answers[key] = vocabulary.confirm(
                    repo, answers["knowledge"], _split(answers["readers"]), value
                )
            answers.pop("confirm_models", None)
            return
        value = _validate(key, value)
        if key in model_interview.KEYS:
            setup.record(key, value)
            return
        if existing is not None:
            raise ValueError("Use apenas as perguntas de modelos para revisar uma equipe pronta.")
        if answers.get(key) != value:
            answers.pop("confirm_models", None)
            if key in ("knowledge", "readers"):
                answers.pop("vocabulary", None)
        if key == "knowledge":
            if value != "-":
                _note(repo, value)
            if (key in answers and answers[key] != value) or value == "-":
                answers.pop("readers", None)
        if key == "reuse" and value != "choose":
            answers.pop("bindings", None)
        answers[key] = value

    def save():
        nonlocal resume
        if draft:
            write_json(draft, setup.draft(identity), replace_draft=resume)
            resume = True

    for pair in updates:
        record(pair)
    pool = agents(resources)
    docs = [
        doc
        for doc in info["docs"]
        if Path(doc).suffix.lower() in (".md", ".txt")
        and not any(_SENSITIVE_PATH.search(part) for part in Path(doc).parts)
    ]
    observed = {
        "stack": info["stack"],
        "docs": docs[:5],
        "agents": sorted(pool)[:12],
        "tests": info.get("tests", [])[:5],
    }

    def evaluate():
        if existing is not None:
            signals = plan(existing, existing["business"], existing["rules"])["risk_signals"]
            status = {
                "inferred": {"risk_signals": signals},
                "confirmed": list(answers),
                "saved_draft": bool(draft),
                "delivery": "local",
            }
            team = existing
        else:
            status = _status(repo, resources, pool, observed, docs, answers, draft)
            if status["next"]:
                return status, None
            config = _config(answers)
            if "vocabulary" in config:
                config["project"] = identity
            if not setup.enabled:
                return status, config
            team = compose(repo, config, resources, observed["stack"])
        proposal = setup.propose(status, team)
        if existing is None and proposal is not None:
            # A CLI ainda vai compor a equipe a partir das respostas originais.
            if "model_policy" in proposal:
                config["model_policy"] = proposal["model_policy"]
            return status, config
        return status, proposal

    status, config = evaluate()
    if updates or not resume or repaired or migrated:
        save()
    if interactive:
        if existing is None:
            print("Inspeção local · " + (", ".join(observed["stack"][:5]) or "tecnologias a confirmar"))
            print(f"Perfis identificados · {len(pool)}. Disponibilidade no cliente a verificar.")
            print("Descreva regras com exemplos fictícios e indique somente notas sanitizadas.")
        else:
            print("Revisão dos modelos · os papéis e o modo de validação da equipe serão mantidos.")
        print("Use /ajuda para ver os comandos, /resumo para ver o andamento ou /pausa para interromper.")
        if answers:
            print("Já confirmado · " + ", ".join(answers))
        if repaired:
            print("Escolha novamente a referência e confirme quem pode ler.")
        displayed = None
        while question := status["next"]:
            if question is not displayed:
                show_question(status)
                displayed = question
            try:
                value = input(question["question"] + " ").strip()
                if value == "/pausa":
                    if not draft:
                        print("Use --draft em uma nova entrevista para poder retomá-la.")
                    break
                if value == "/ajuda":
                    _terminal_help()
                    continue
                if value == "/resumo":
                    _terminal_summary(status)
                    continue
                if value == "/sugestao":
                    if question["key"] == "confirm_models":
                        print("Responda sim ou não para decidir sobre a política de modelos.")
                        continue
                    recommendation = question.get("recommendation")
                    if recommendation is None:
                        print("Esta pergunta não tem recomendação.")
                        continue
                    value = recommendation["value"]
                if value == "/corrigir" or value.startswith("/corrigir "):
                    record(value.removeprefix("/corrigir").strip())
                else:
                    record(question["key"] + "=" + value)
            except (EOFError, KeyboardInterrupt):
                print()
                break
            except ValueError as error:
                print(error)
                continue
            status, config = evaluate()
            save()
        if status["next"] is None:
            print("Próximos passos · " + " ".join(status["next_steps"]))
    return status, config
