"""Offline task planning and bounded, role-scoped context."""

import json
import os
import re
import stat
import unicodedata
from pathlib import Path

_HIGH_RISK = {
    "pagamentos ou dinheiro": r"\b(?:pagamentos?|payments?|dinheiro|money|cobrancas?|billing|refunds?|estornos?)\b",
    "permissões ou acesso": r"\b(?:permiss(?:ao|oes)|permissions?|autenticacao|authentication|autorizacao|authorization|credenciais?|credentials?|access control|isolamento entre)\b",
    "migração de dados": r"\b(?:migrac\w+|migrat\w+)\b",
    "exclusão de dados": r"\b(?:apagar|remover|excluir|deletar|delete|drop|purge)\s+(?:\w+\s+){0,3}(?:dados|registros|tabelas|data|records|tables)\b",
    "reincidência ou causa desconhecida": r"\b(?:reinciden\w*|recorren\w*|unknown cause|causa (?:ainda )?desconhecida)\b",
}
_READ_ONLY = {
    "analysis": r"^(?:analis\w*|analy[sz]\w*|investig\w*|avali\w*|diagnostic\w*|inspec\w*|inspect|revis\w*|review)\b",
    "inventory": r"^(?:list\w*|enumer\w*|inventari\w*)\b",
    "validation": r"^(?:test\w*|verific\w*|valid\w*|verify|chec\w*)\b",
}
_EDIT = r"\b(?:e|and)\s+(?:corrij[ae]|corrigir|fix|implemente|implementar|implement|altere|alterar|edite|editar|modify)\b"
_LEAN_SENSITIVE = re.compile(
    r"\b(?:qa|quality assurance|(?:conferencias?|validac(?:ao|oes)|revis(?:ao|oes)|testes?) independentes?|"
    r"independent (?:check|review|validation|test)|security|seguranca|privacy|privacidade|"
    r"queues?|filas?|production|producao|deploy|rollback|concurren\w*|concorrencia)\b"
)
_DOCS = r"\b(?:readme|documentacao|documentation|docs|ortografia|typo|pontuacao|gramatica|redacao)\b"
_UI = r"\b(?:frontend|interface|layout|tela|button|botao|acessibilidade|accessibility)\b"
_BACKEND = r"\b(?:backend|api|endpoint|servidor|server|database|banco de dados)\b"
_SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"
    r"|\b(?:gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|sk-(?:proj-)?[\w-]{16,})"
    r"|\b[a-z][a-z0-9+.-]*://[^\s:/?#@]+:[^\s/@]+@"
    r"|\bauthorization\b[\s\"']*:\s*[\w-]+\s+\S+"
    r"|\b(?:[\w-]*[_-])?(?:password|passwd|senha|secret|token|api[-_ ]?key|chave[-_ ]?api)"
    r"[\w-]*[\s\"']*[:=]\s*\S+",
    re.IGNORECASE,
)
_SENSITIVE_PATH = re.compile(
    r"(?:^|[_.-])(?:secrets?|segredos?|credencia(?:l|is)|credentials?|"
    r"passwd|passwords?|senhas?|tokens?|chaves?|keys?)(?:$|[_.-])",
    re.IGNORECASE,
)
_EXCLUDED_DIRECTORIES = {"venv", "node_modules", "vendor", "__pycache__"}
_MAX_NOTE_SIZE = 64 * 1024


def _normalized(value: str) -> str:
    folded = unicodedata.normalize("NFKD", value.casefold())
    return "".join(character for character in folded if not unicodedata.combining(character))


def _safe_text(value: str) -> str:
    if _SECRET.search(value):
        return "[conteúdo omitido por conter possível credencial]"
    return value


def _intent(task: str) -> str:
    task = re.sub(r"^(?:(?:por favor[:,]?|please[:,]?|apenas|somente|so|quero|que voce)\s+)+", "", task)
    if re.search(
        r"\b(?:sem (?:mexer|tocar) em nada|sem (?:alterar|modificar) nada|somente leitura|read[- ]only)\b",
        task,
    ):
        return "analysis"
    if re.match(r"^(?:entend\w*|explique|explicar|explain)\b", task):
        return "analysis"
    if re.match(r"^(?:retom\w*|resume)\b", task):
        return "resume"
    for intent, pattern in _READ_ONLY.items():
        if re.search(pattern, task) and not re.search(_EDIT, task):
            return intent
    return "change"


def _work(
    intent: str, level: str, docs: bool, mode: str, area: str | None
) -> list[tuple[str, tuple[str, ...]]]:
    if intent == "resume":
        return []
    if intent == "analysis":
        return [("análise", ("analyze", "review", "develop"))]
    if intent == "inventory":
        return [("inventário", ("analyze", "review", "develop"))]
    if intent == "validation":
        work = [("validação", ("test", "qa"))]
        if level == "high":
            work.append(("validação funcional", ("qa",)))
        return work

    implementation = ("develop",)
    if docs and level == "low":
        implementation = ("docs", "develop")
    elif area is not None:
        implementation = (area, "develop")
    work = [("implementação", implementation)]

    if level == "low":
        work.append(("conferência independente", ("review", "test", "qa")))
    else:
        work.append(("testes", ("test",)))
    if (
        level == "high"
        or mode == "rigorous"
        or (mode == "balanced" and area == "frontend" and level != "low")
    ):
        work.append(("QA funcional", ("qa",)))
    if level == "high" or (mode == "rigorous" and level != "low"):
        work.append(("revisão independente", ("review",)))
    return work


def _assign(roles: list[dict], work: list[tuple[str, tuple[str, ...]]]) -> dict[int, str]:
    """Find separate roles for the requested responsibilities."""
    candidates = []
    for _, capabilities in work:
        ordered = sorted(
            (role for role in roles if set(capabilities).intersection(role["capabilities"])),
            key=lambda role: (
                3 if role["origin"] == "missing" else {True: 0, None: 1, False: 2}[role["available"]],
                next(i for i, capability in enumerate(capabilities) if capability in role["capabilities"]),
                role["origin"] != "existing",
            ),
        )
        candidates.append([role["id"] for role in ordered])
    assignments = {}

    def assign(slot: int, seen: set[str]) -> bool:
        for role_id in candidates[slot]:
            if role_id in seen:
                continue
            seen.add(role_id)
            if role_id not in assignments or assign(assignments[role_id], seen):
                assignments[role_id] = slot
                return True
        return False

    for slot in range(len(work)):
        assign(slot, set())
    return {slot: role_id for role_id, slot in assignments.items()}


def sensitive_scope(scope):
    text = _normalized(re.sub(r"[/_.-]", " ", " ".join(scope)))
    return bool(
        _LEAN_SENSITIVE.search(text) or any(re.search(pattern, text) for pattern in _HIGH_RISK.values())
    )


def _lean_decision(team, intent, level, area, scope, acceptance, text, roles, assignments):
    if team["mode"] == "rigorous":
        return "O modo rigoroso mantém as conferências previstas."
    if intent != "change" or level != "low" or area is not None or _LEAN_SENSITIVE.search(text):
        return "A tarefa precisa ser uma alteração simples de baixo risco."
    if not scope or len(scope) > 2:
        return "O plano enxuto exige um escopo de um ou dois arquivos."
    if sensitive_scope(scope):
        return "O escopo indica arquivos que exigem conferência."
    if not acceptance or not all(item.strip() and not _SECRET.search(item) for item in acceptance):
        return "Informe critérios de aceite que possam orientar o autoteste."
    if assignments.get(1) in team["required"]:
        return "A conferência foi atribuída a um papel obrigatório."
    implementer = roles.get(assignments.get(0), {})
    if implementer.get("code_access", "scoped-edit") != "scoped-edit" or not implementer:
        return "A tarefa exige um perfil de implementação com edição no escopo."
    return None


def mode_option(parser):
    parser.add_argument(
        "--mode",
        choices=("auto", "economic", "balanced", "rigorous"),
        help="adaptar esta tarefa sem alterar a configuração da equipe",
    )


def plan(
    team: dict,
    task: str,
    acceptance: list[str],
    risk: str = "auto",
    *,
    mode: str | None = None,
    lean: bool = False,
    scope: list[str] | None = None,
) -> dict:
    """Suggest responsibilities and surface gaps without contacting a client."""
    if not isinstance(task, str) or not task.strip():
        raise ValueError("Informe o objetivo da tarefa.")
    if not isinstance(acceptance, list) or any(not isinstance(item, str) for item in acceptance):
        raise ValueError("Os critérios devem ser uma lista de textos.")
    if type(lean) is not bool:
        raise ValueError("Seleção inválida do plano enxuto.")
    if risk not in ("auto", "low", "normal", "high"):
        raise ValueError("Risco inválido. Use auto, low, normal ou high.")

    if mode is not None:
        from .adaptive import choose

        if lean:
            raise ValueError("Escolha --mode ou --lean, sem combinar os dois.")
        decision = choose(team, task, acceptance, risk, scope or [], mode)
        # A revisão rigorosa usa as mesmas dependências da equipe rigorosa.
        selected = dict(team, mode=decision["effective"])
        result = plan(selected, task, acceptance, decision["risk"], lean=decision["lean"], scope=scope)
        result["adaptive"] = decision
        result["requested_risk"] = risk
        if risk == "auto" or result["risk"] != risk:
            result["risk_source"] = "heuristic"
        return result

    normalized = _normalized(task.strip())
    description = _normalized(" ".join([task, *acceptance]))
    detected = [reason for reason, pattern in _HIGH_RISK.items() if re.search(pattern, description)]
    docs = bool(re.search(_DOCS, normalized))
    area = None
    if re.search(_UI, normalized):
        area = "frontend"
    elif re.search(_BACKEND, normalized):
        area = "backend"
    intent = _intent(normalized)
    risk_level = risk
    if detected:
        risk_level = "high"
    elif risk == "auto":
        if docs and area is None:
            risk_level = "low"
        else:
            risk_level = "normal"
    work = _work(intent, risk_level, docs, team["mode"], area)
    roles = {role["id"]: role for role in team["roles"]}
    assignments = _assign(team["roles"], work)
    lean_info = {}
    if lean:
        reason = _lean_decision(
            team, intent, risk_level, area, scope, acceptance, description, roles, assignments
        )
        lean_info["lean"] = {
            "applied": reason is None,
            "reason": reason or "O implementador executa o autoteste e relata as evidências.",
        }
        if reason is None:
            work = [("implementação e autoteste com evidências dos critérios de aceite", work[0][1])]
    pending = []
    if intent == "resume":
        pending.append("A retomada depende da conferência da tarefa e das evidências anteriores.")
    selected = []
    reasons = {}
    steps = [
        {
            "role": assignments[slot],
            "responsibility": "roteiro de QA a partir dos critérios",
            "phase": "preparation",
        }
        for slot, (responsibility, _) in enumerate(work)
        if responsibility == "QA funcional" and slot in assignments
    ]

    code_access = {}
    for slot, (responsibility, capabilities) in enumerate(work):
        role_id = assignments.get(slot)
        if role_id is None:
            expected = " ou ".join(capabilities)
            pending.append(f"Falta um papel independente para {responsibility} ({expected}).")
            continue
        selected.append(role_id)
        if intent == "change" and slot == 0:
            code_access[role_id] = roles[role_id].get("code_access", "scoped-edit")
        reasons[role_id] = (
            f"{responsibility[0].upper() + responsibility[1:]}, considerando o risco {risk_level} e o modo {team['mode']}."
        )
        step = {"role": role_id, "responsibility": responsibility}
        if responsibility == "QA funcional":
            step["phase"] = "validation"
            step["independent_session"] = True
        steps.append(step)

    for role_id in team["required"]:
        if role_id not in roles:
            pending.append(f"Papel obrigatório ausente da equipe ({role_id}).")
        elif role_id not in reasons:
            selected.append(role_id)
            reasons[role_id] = "Papel obrigatório pelas regras da equipe."
            steps.append(
                {"role": role_id, "responsibility": "participação obrigatória conforme a missão do papel"}
            )

    blockers = pending.copy()
    for role_id in selected:
        profile = roles[role_id]
        available = profile["available"]
        if profile["origin"] == "missing":
            pending.append(f"Papel {role_id} precisa de um perfil elegível.")
            blockers.append(pending[-1])
        if available is None:
            pending.append(f"Disponibilidade de {role_id} ainda não confirmada na sessão.")
        elif not available:
            pending.append(f"Papel {role_id} indisponível na sessão.")
            blockers.append(pending[-1])
    return {
        "project": team["project"],
        "task": _safe_text(task.strip()),
        "acceptance": [_safe_text(item) for item in acceptance],
        "intent": intent,
        "risk": risk_level,
        "risk_signals": detected,
        "risk_source": "heuristic" if risk == "auto" or risk_level != risk else "explicit",
        "requested_risk": risk,
        "roles": selected,
        "code_access": {key: code_access.get(key, "read-only") for key in selected},
        "reasons": reasons,
        "steps": steps,
        "excluded": [role_id for role_id in roles if role_id not in reasons],
        "available": {role_id: roles[role_id]["available"] for role_id in selected},
        "agents": {
            role_id: {"name": roles[role_id]["agent"], "origin": roles[role_id]["origin"]}
            for role_id in selected
        },
        "pending": pending,
        "blockers": blockers,
        "executed": False,
        **lean_info,
    }


def _bytes(value: dict) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _clip(value: dict, field: str, content: str, result: dict, limit: int) -> bool:
    """Keep the largest text prefix within the JSON budget."""
    value[field] = content[:limit]
    if len(content) <= limit and _bytes(result) <= limit:
        return False
    low, high = 0, min(len(content), limit)
    while low < high:
        mid = (low + high + 1) // 2
        value[field] = content[:mid]
        if _bytes(result) <= limit:
            low = mid
        else:
            high = mid - 1
    value[field] = content[:low]
    return True


def _append_text(result: dict, field: str, items: list[str], limit: int) -> bool:
    for item in items:
        result[field].append(_safe_text(item))
        if _bytes(result) > limit:
            result[field].pop()
            return True
    return False


def _note_path(path: str) -> list[str]:
    parts = path.split("/")
    if (
        _SECRET.search(path)
        or "\\" in path
        or ":" in path
        or any(ord(character) < 32 for character in path)
        or any(
            not part
            or part.startswith(".")
            or _SENSITIVE_PATH.search(part)
            or part.casefold() in _EXCLUDED_DIRECTORIES
            for part in parts
        )
        or Path(parts[-1]).suffix.casefold() not in {".md", ".txt"}
    ):
        raise ValueError("Fonte de conhecimento fora dos caminhos permitidos.")
    return parts


def _read_note(repo: Path, parts: list[str]) -> str:
    if not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise OSError("Leitura segura com descritores de diretório indisponível neste sistema.")

    directory_flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    directory = os.open(repo, directory_flags)
    try:
        for part in parts[:-1]:
            child = os.open(part, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        before = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise OSError("A fonte deve ser um arquivo de texto regular e independente.")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        file = os.open(parts[-1], flags, dir_fd=directory)
        try:
            entry = os.fstat(file)
            if not os.path.samestat(before, entry) or entry.st_nlink != 1:
                raise OSError("A fonte mudou durante a leitura.")
            with os.fdopen(file, "rb", closefd=False) as stream:
                content = stream.read(_MAX_NOTE_SIZE + 1)
        finally:
            os.close(file)
    finally:
        os.close(directory)
    if len(content) > _MAX_NOTE_SIZE or b"\0" in content:
        raise ValueError("A fonte excede o limite de leitura ou não é texto.")
    note = content.decode("utf-8")
    if _SECRET.search(note):
        raise ValueError("A fonte contém possível credencial.")
    return note


def context(team: dict, plan: dict, role: str, repo: Path, limit: int = 4000) -> dict:
    """Build a role-specific context within a compact UTF-8 JSON byte limit."""
    if plan.get("project") != team["project"]:
        raise ValueError("O plano pertence a outro projeto.")
    profile = next((item for item in team["roles"] if item["id"] == role), None)
    if profile is None or role not in plan["roles"]:
        raise ValueError("O papel não foi previsto neste plano.")
    if type(limit) is not int or limit <= 0:
        raise ValueError("O limite de contexto deve ser um número inteiro positivo.")

    sources = [source for source in team["knowledge"] if role in source["roles"]]
    result = {
        "role": role,
        "intent": plan["intent"],
        "code_access": plan["code_access"][role],
        "objective": "",
        "acceptance": [],
        "mission": "",
        "business": "",
        "responsibilities": [],
        "instructions": [],
        "rules": [],
        "skills": [],
        "tools": [],
        "sources": [],
        "truncated": False,
        "reads": len(sources),
        "sources_omitted": len(sources),
    }
    # Reserve space for the counters before including any content.
    if _bytes(result) > limit:
        raise ValueError("O limite de contexto não comporta os campos mínimos.")
    omitted = _clip(result, "objective", _safe_text(plan["task"]), result, limit)
    omitted |= _append_text(result, "acceptance", plan["acceptance"], limit)
    omitted |= _clip(result, "mission", _safe_text(profile["mission"]), result, limit)
    responsibilities = [step["responsibility"] for step in plan.get("steps", []) if step["role"] == role]
    omitted |= _append_text(result, "responsibilities", responsibilities, limit)
    omitted |= _append_text(result, "instructions", profile["instructions"], limit)
    omitted |= _append_text(result, "rules", team["rules"], limit)
    omitted |= _clip(result, "business", _safe_text(team.get("business", "")), result, limit)
    # These names express preferences; session capabilities stay under client control.
    omitted |= _append_text(result, "skills", profile.get("skills", []), limit)
    omitted |= _append_text(result, "tools", profile.get("tools", []), limit)

    reads = 0
    for source in sources:
        try:
            parts = _note_path(source["path"])
        except ValueError:
            continue
        entry = {"path": source["path"], "topic": _safe_text(source["topic"]), "text": ""}
        result["sources"].append(entry)
        if _bytes(result) >= limit:
            result["sources"].pop()
            continue
        try:
            reads += 1
            note = _read_note(repo, parts)
        except (OSError, ValueError):
            result["sources"].pop()
            continue
        omitted |= _clip(entry, "text", note, result, limit)

    result["reads"] = reads
    result["sources_omitted"] = len(sources) - len(result["sources"])
    result["truncated"] = omitted or result["sources_omitted"] > 0
    return result
