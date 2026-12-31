"""Propostas de equipe e vínculos locais, sem invocar o cliente."""

from __future__ import annotations

import re
from pathlib import Path

from .workspace import clean, project_id

MODES = ("economic", "balanced", "rigorous")
POLICIES = ("complete", "only", "independent", "choose")
SLUG = re.compile(r"[a-z][a-z0-9_-]{0,31}")
AGENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
VERIFY_INSTRUCTION = "Valide as regras do projeto sem alterar a implementação."
DEFAULTS = (
    ("dev", "Implementar o menor ajuste que atende ao pedido e testar a mudança.", "develop"),
    ("tester", "Comparar testes da base e da mudança e identificar regressões.", "test"),
    ("qa", "Verificar os critérios de aceite sob o ponto de vista do usuário.", "qa"),
    ("reviewer", "Revisar riscos e efeitos colaterais com independência, em leitura.", "review"),
)
HINTS = {
    "develop": r"dev|developer|desenvolvedor|backend|frontend|programador|implementação",
    "test": r"tester|pytest|testes automatizados|test|unitários",
    "qa": r"qa|funcional|aceite",
    "review": r"review|reviewer|revisor|revisão",
}


def slug(value: str) -> str:
    if not isinstance(value, str) or not SLUG.fullmatch(value) or not clean(value):
        raise ValueError("Identificador inválido. Use letras minúsculas, números, _ ou -.")
    return value.strip()


def strings(items, *, identifiers=False):
    if not isinstance(items, list) or len(items) > 64:
        raise ValueError("Esperava uma lista com até 64 itens.")
    return list(dict.fromkeys(slug(x) if identifiers else clean(x) for x in items))


def agents(resources):
    """Recursos instalados não comprovam disponibilidade na sessão."""
    return {
        r["name"]: r
        for r in resources
        if r["kind"] == "agent"
        and r["source"] in ("personal", "project")
        and r.get("preferred", True)
        and r.get("enabled") is not False
        and AGENT.fullmatch(r["name"])
        and not r["name"].startswith("bugnaldo-")
    }


def _suggest(pool, caps, used):
    patterns = [rf"\b(?:{HINTS.get(c, re.escape(c))})\b" for c in caps]
    matches = []
    for name, r in pool.items():
        if name in used:
            continue
        label = re.sub("[-_.]", " ", name.lower())
        doc = (r.get("description") or "").lower()
        score = max(2 * bool(re.search(p, label)) + bool(re.search(p, doc)) for p in patterns)
        if score:
            matches.append((-score, r["source"] != "project", name))
    return min(matches)[2] if matches else None


def note_path(repo: Path | None, value: str) -> Path:
    path = Path(clean(value))
    if (
        path.is_absolute()
        or path.suffix.lower() not in (".md", ".txt")
        or any(part.startswith(".") for part in path.parts)
    ):
        raise ValueError("Forneça uma nota .md ou .txt dentro do projeto.")
    if repo is None:
        # A consulta por papel abre somente as fontes selecionadas, sem seguir links.
        return path
    full = repo / path
    if full.resolve() != full or not full.is_file() or full.stat().st_nlink != 1:
        raise ValueError("Nota ausente ou com link. Escolha outro caminho.")
    return path


def _knowledge(items, ids, repo):
    if not isinstance(items, list) or len(items) > 64:
        raise ValueError("Informe até 64 referências de conhecimento.")
    result = []
    for item in items:
        if not isinstance(item, dict) or item.keys() - {"path", "roles", "topic"}:
            raise ValueError("Referência de conhecimento inválida.")
        path = note_path(repo, item.get("path"))
        roles = strings(item.get("roles"), identifiers=True)
        if not roles or not set(roles) <= ids:
            raise ValueError("Indique os papéis autorizados para cada nota.")
        result.append({"path": path.as_posix(), "roles": roles, "topic": clean(item.get("topic", path.stem))})
    return result


def _role(role, pool, used, config, project):
    if not isinstance(role, dict) or role.keys() - {
        "id",
        "mission",
        "capabilities",
        "instructions",
        "agent",
        "origin",
        "available",
        "code_access",
        "reason",
        "skills",
        "tools",
    }:
        raise ValueError("Papel ou campo de papel inválido.")
    key = slug(role.get("id"))
    caps = strings(role.get("capabilities"), identifiers=True)
    if not caps:
        raise ValueError("Informe pelo menos uma capacidade por papel.")
    can_edit = bool({"develop", "frontend", "backend", "docs"}.intersection(caps))
    access = "scoped-edit" if can_edit else "read-only"
    if role.get("code_access", access) != access:
        raise ValueError("O limite de edição deve corresponder às capacidades do papel.")
    origin = role.get("origin")
    if origin not in (None, "missing", "generated", "existing"):
        raise ValueError("Origem de agente inválida.")
    policy = config.get("reuse", "complete")
    agent = config.get("bindings", {}).get(key, role.get("agent"))
    if agent is not None and (not isinstance(agent, str) or not AGENT.fullmatch(agent) or not clean(agent)):
        raise ValueError("Nome de agente inválido.")
    if origin == "generated":
        if agent not in (None, f"bugnaldo-{project}-{key}"):
            raise ValueError("Nome do perfil gerado não corresponde à equipe.")
        agent = None
    if agent and policy == "independent":
        raise ValueError("Um time independente não aceita vínculos externos.")
    reason = "Perfil escolhido explicitamente."
    if not agent and origin is None and policy in ("only", "complete"):
        agent = _suggest(pool, caps, used)
        reason = "Capacidade inferida pelo nome ou descrição. Confirme no cliente."
    if agent:
        if agent in used:
            raise ValueError("Use vínculos distintos para os papéis independentes.")
        used.add(agent)
        origin = "existing" if agent in pool else "missing"
    elif policy == "only" or origin in ("missing", "existing"):
        agent, origin = None, "missing"
    else:
        agent, origin = f"bugnaldo-{project}-{key}", "generated"
        reason = "Novo perfil proposto para este projeto."
    if origin == "missing":
        reason = "Falta um perfil local elegível. Escolha outro vínculo ou gere uma alternativa."
    return {
        "id": key,
        "mission": clean(role.get("mission")),
        "capabilities": caps,
        "agent": agent,
        "origin": origin,
        "available": None,
        "code_access": access,
        "reason": reason,
        "instructions": strings(role.get("instructions", [])),
        "skills": strings(role.get("skills", [])),
        "tools": strings(role.get("tools", [])),
    }


def compose(repo: Path, config: dict, resources: list[dict], stack: list[str], *, defer_notes=False) -> dict:
    """Gera ou revalida a equipe sem conceder permissões a partir do arquivo."""
    project = project_id(repo)
    if config.get("project", project) != project:
        raise ValueError("Essa equipe pertence a outro checkout.")
    if type(config.get("schema", 1)) is not int or config.get("schema", 1) != 1:
        raise ValueError("Versão de equipe incompatível.")
    mode, policy = config.get("mode", "balanced"), config.get("reuse", "complete")
    if mode not in MODES or policy not in POLICIES:
        raise ValueError("Modo ou estratégia de reaproveitamento inválidos.")
    if config.get("delivery", "local") != "local":
        raise ValueError("Apenas entrega local é suportada.")
    allowed = {
        "project",
        "mode",
        "reuse",
        "schema",
        "delivery",
        "business",
        "rules",
        "knowledge",
        "vocabulary",
        "required",
        "roles",
        "bindings",
        "model_policy",
        "stack",
    }
    if config.keys() - allowed:
        raise ValueError("Há campos de equipe desconhecidos. Confira o exemplo manual.")
    roles = config.get("roles")
    if "roles" not in config:
        roles = []
        for key, mission, capability in DEFAULTS:
            instructions = []
            if stack and key in ("dev", "tester"):
                instructions.append(
                    "Confirme as tecnologias detectadas antes de agir: " + ", ".join(stack) + "."
                )
            if key in ("qa", "reviewer"):
                instructions.append(VERIFY_INSTRUCTION)
            roles.append(
                {"id": key, "mission": mission, "capabilities": [capability], "instructions": instructions}
            )
    if not isinstance(roles, list) or not 1 <= len(roles) <= 64:
        raise ValueError("Defina de 1 a 64 papéis.")
    bindings = config.get("bindings", {})
    if not isinstance(bindings, dict):
        raise ValueError("Vínculos devem relacionar papel a nome de agente.")
    reserved = set()
    for r in roles:
        if not isinstance(r, dict):
            raise ValueError("Papel inválido.")
        name = bindings.get(slug(r.get("id")), r.get("agent"))
        if isinstance(name, str):
            reserved.add(name)
    pool, used = agents(resources), set()
    suggested = {k: v for k, v in pool.items() if k not in reserved}
    proposed = []
    for r in roles:
        candidates = pool if r.get("agent") or r["id"] in bindings else suggested
        proposed.append(_role(r, candidates, used, config, project))
    ids = {r["id"] for r in proposed}
    if len(ids) != len(proposed):
        raise ValueError("Há papéis repetidos.")
    required = strings(config.get("required", []), identifiers=True)
    if (set(required) | set(bindings)) - ids:
        raise ValueError("Um vínculo ou requisito se refere a um papel desconhecido.")
    team = {
        "schema": 1,
        "project": project,
        "reuse": policy,
        "mode": mode,
        "delivery": "local",
        "business": clean(config.get("business", "Projeto de software")),
        "stack": stack,
        "roles": proposed,
        "rules": strings(config.get("rules", [])),
        "required": required,
        "knowledge": _knowledge(config.get("knowledge", []), ids, None if defer_notes else repo),
    }
    if "vocabulary" in config:
        from . import vocabulary

        if "project" not in config:
            raise ValueError("Use a entrevista ou revise a equipe para confirmar expressões neste checkout.")
        entries = vocabulary.validate(config["vocabulary"], team["knowledge"])
        if entries:
            team["vocabulary"] = entries
    if "model_policy" in config:
        from .policy import catalog

        team["model_policy"] = catalog(config["model_policy"])
    return team
