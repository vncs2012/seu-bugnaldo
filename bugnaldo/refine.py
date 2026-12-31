"""Revisão local de uma proposta de equipe, sem instalar perfis."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from . import vocabulary
from .discovery import discover_agents
from .team import agents, compose, note_path, slug
from .workspace import clean, external, write_json

_CATALOG_MARKER = ".seu-bugnaldo-publico.json"
_ORIGINS = {"existing": "vínculo local", "generated": "perfil proposto", "missing": "vínculo pendente"}
_FIELDS = {
    "role": "Papel",
    "mission": "Missão",
    "capabilities": "Capacidades",
    "instructions": "Orientações",
    "code_access": "Acesso ao código",
    "binding": "Vínculo",
    "knowledge": "Notas do papel",
    "vocabulary": "Expressões confirmadas",
    "required": "Obrigatoriedade",
    "reuse": "Reaproveitamento",
}


def add_parser(operations):
    command = operations.add_parser("refine", help="Revisar uma equipe que já foi salva")
    command.add_argument("--repo", type=Path, default=Path.cwd(), help="raiz do projeto")
    command.add_argument("--codex-home", type=Path, help="catálogo de origem para leitura")
    command.add_argument("--json", action="store_true", help="resposta JSON v1")
    command.add_argument("--team", type=Path, required=True, help="arquivo da equipe salva")
    command.add_argument("--out", type=Path, help="novo arquivo da equipe fora do projeto e dos catálogos")
    command.add_argument("--dry-run", action="store_true", help="validar a revisão e a saída sem gravar")
    command.add_argument("--role", required=True, help="ID do papel a revisar")
    command.add_argument("--add", action="store_true", help="acrescentar um novo papel à equipe")
    command.add_argument("--require", action="store_true", help="tornar o papel obrigatório nos planos")
    command.add_argument("--mission", help="nova missão do papel")
    command.add_argument("--instruction", action="append", default=[], help="orientação adicional, repetível")
    command.add_argument(
        "--specialty", action="append", default=[], help="ID de capacidade adicional, repetível"
    )
    command.add_argument("--note", help="nota .md ou .txt no projeto a vincular ao papel")
    command.add_argument("--note-topic", help="assunto da nota indicada em --note")
    command.add_argument(
        "--vocabulary", help="substituir as expressões deste papel em --note (linha:expressão|...) ou - para retirar"
    )
    binding = command.add_mutually_exclusive_group()
    binding.add_argument("--bind", help="nome de um agente elegível encontrado no inventário")
    binding.add_argument("--alternative", action="store_true", help="propor um perfil próprio para o papel")
    command.add_argument(
        "--reuse", choices=("complete",), help="permitir alternativa em equipe só de vínculos"
    )
    command.add_argument("--remove", action="store_true", help="remover o papel da proposta")
    command.add_argument(
        "--drop-references", action="store_true", help="remover também as referências ao papel"
    )
    return command


def _output(path, repo, home):
    if path is None:
        return None
    out = external(path, repo)
    protected = (home.resolve(), (home.expanduser().absolute().parent / ".agents").resolve())
    if (
        any(out.is_relative_to(root) for root in protected)
        or any(part in (".codex", ".agents", ".git") for part in out.parts)
        or any((parent / _CATALOG_MARKER).exists() for parent in out.parents)
    ):
        raise ValueError("Escolha uma saída fora dos catálogos e dos metadados do projeto.")
    if out.exists():
        raise ValueError("A saída já existe. Escolha outro arquivo para a equipe revisada.")
    if any(parent.exists() and not parent.is_dir() for parent in out.parents):
        raise ValueError("Escolha um diretório válido para a saída.")
    return out


def _note(config, repo, key, path, topic):
    path = note_path(repo, path).as_posix()
    topic = clean(topic) if topic is not None else None
    for note in config["knowledge"]:
        if note["path"] == path and (topic is None or note["topic"] == topic):
            if key not in note["roles"]:
                note["roles"].append(key)
            return
    config["knowledge"].append({"path": path, "roles": [key], "topic": topic or Path(path).stem})


def _remove(config, role, drop_references):
    key = role["id"]
    required = key in config["required"]
    notes = [note for note in config["knowledge"] if key in note["roles"]]
    if (required or notes) and not drop_references:
        raise ValueError("O papel é obrigatório ou tem notas vinculadas. Confirme com --drop-references.")
    if required:
        config["required"].remove(key)
    for note in notes:
        note["roles"].remove(key)
    config["knowledge"] = [note for note in config["knowledge"] if note["roles"]]
    vocabulary.remove(config, key)
    config["roles"].remove(role)


def _edit(a, config, role, repo, resources):
    if a.mission is not None:
        role["mission"] = a.mission
    role["capabilities"] = list(dict.fromkeys([*role["capabilities"], *(slug(item) for item in a.specialty)]))
    role["instructions"] = list(
        dict.fromkeys([*role["instructions"], *(clean(item) for item in a.instruction)])
    )
    if a.require and role["id"] not in config["required"]:
        config["required"].append(role["id"])
    if a.specialty:
        # compose deriva o acesso das capacidades após cada mudança.
        role.pop("code_access", None)
    if a.vocabulary is not None:
        path = note_path(repo, a.note).as_posix()
        key = role["id"]
        if not any(n["path"] == path and key in n["roles"] for n in config["knowledge"]):
            raise ValueError("A nota precisa estar autorizada para este papel antes da confirmação.")
        vocabulary.remove(config, key, path)
        if a.vocabulary != "-":
            entries = vocabulary.confirm(repo, path, [key], a.vocabulary)
            config.setdefault("vocabulary", []).extend(entries)
    elif a.note is not None:
        _note(config, repo, role["id"], a.note, a.note_topic)
    if a.bind is not None:
        if a.bind not in agents(resources):
            raise ValueError("Escolha um agente elegível encontrado no inventário local.")
        role.update(agent=a.bind, origin="existing")
    if a.alternative:
        if role.get("origin") != "existing":
            raise ValueError("Escolha um papel vinculado a um agente existente para propor uma alternativa.")
        if config["reuse"] == "only" and a.reuse is None:
            raise ValueError("Confirme --reuse complete para permitir um perfil próprio nesta equipe.")
        if a.reuse is not None:
            config["reuse"] = a.reuse
        role.update(agent=None, origin="generated")


def _changes(before, after, key):
    old = next((role for role in before["roles"] if role["id"] == key), None)
    new = next((role for role in after["roles"] if role["id"] == key), None)
    changes = []

    def add(field, previous, revised):
        changes.append({"field": field, "before": previous, "after": revised})

    labels = {"read-only": "só leitura", "scoped-edit": "edição no escopo"}
    if old is None:
        add("role", "ausente", "incluído")
        add("capabilities", "nenhuma", new["capabilities"])
        add("code_access", "nenhum", labels[new["code_access"]])
        add("binding", "nenhum", _ORIGINS[new["origin"]])
    elif new is None:
        add("role", "presente", "removido")
    else:
        if old["mission"] != new["mission"]:
            add("mission", old["mission"], new["mission"])
        if old["capabilities"] != new["capabilities"]:
            add("capabilities", old["capabilities"], new["capabilities"])
        if old["instructions"] != new["instructions"]:
            add("instructions", len(old["instructions"]), len(new["instructions"]))
        if old["code_access"] != new["code_access"]:
            add("code_access", labels[old["code_access"]], labels[new["code_access"]])
        if (old["agent"], old["origin"]) != (new["agent"], new["origin"]):
            revised = _ORIGINS[new["origin"]]
            if old["origin"] == new["origin"]:
                revised += " atualizado"
            add("binding", _ORIGINS[old["origin"]], revised)
    old_notes, new_notes = (
        sum(key in note["roles"] for note in team["knowledge"]) for team in (before, after)
    )
    if old_notes != new_notes:
        add("knowledge", old_notes, new_notes)
    old_terms, new_terms = (
        [item for item in t.get("vocabulary", []) if key in item["roles"]] for t in (before, after)
    )
    if old_terms != new_terms:
        add("vocabulary", len(old_terms), f"{len(new_terms)} após revisão")
    was_required, is_required = key in before["required"], key in after["required"]
    if is_required and not was_required:
        add("required", "opcional", "obrigatório")
    elif was_required and not is_required:
        add("required", "obrigatório", "referência removida")
    if before["reuse"] != after["reuse"]:
        add("reuse", "somente vínculos", "vínculos e perfis próprios")
    return changes


def run(a, repo, home, team):
    """Revalida a equipe revisada e salva em uma saída nova, quando solicitada."""
    edits = (
        a.add,
        a.require,
        a.mission is not None,
        a.instruction,
        a.specialty,
        a.note is not None,
        a.bind is not None,
        a.alternative,
    )
    if a.remove and any(edits):
        raise ValueError("Use --remove em uma revisão sem outros ajustes de papel.")
    if not (a.remove or any(edits)):
        raise ValueError("Informe pelo menos um ajuste para o papel.")
    if a.drop_references and not a.remove:
        raise ValueError("Use --drop-references com --remove.")
    if a.vocabulary is not None and (a.note is None or a.note_topic is not None):
        raise ValueError("Use --vocabulary com --note e sem --note-topic.")
    if a.note_topic is not None and a.note is None:
        raise ValueError("Use --note-topic com --note.")
    if a.reuse is not None and not a.alternative:
        raise ValueError("Use --reuse com --alternative.")
    key = slug(a.role)
    revised = deepcopy(team)
    role = next((item for item in revised["roles"] if item["id"] == key), None)
    if a.add:
        if role is not None:
            raise ValueError("O papel já existe. Escolha um novo ID para usar --add.")
        if a.mission is None or not a.specialty:
            raise ValueError("Use --mission e --specialty para definir o novo papel.")
        role = {"id": key, "capabilities": [], "instructions": []}
        revised["roles"].append(role)
    elif role is None:
        raise ValueError("Escolha um papel da equipe salva ou confirme a inclusão com --add.")
    out = _output(a.out, repo, home)
    resources = discover_agents(repo, home)
    if a.remove:
        _remove(revised, role, a.drop_references)
    else:
        _edit(a, revised, role, repo, resources)
    revised = compose(repo, revised, resources, team["stack"])
    changes = _changes(team, revised, key)
    saved = bool(out and not a.dry_run)
    if saved:
        write_json(out, revised)
    return {"team": revised, "role": key, "changes": changes, "saved_team": saved, "installed": False}


def human(data):
    print(f"Revisão da equipe · {data['role']}")
    for item in data["changes"]:
        before, after = (
            ", ".join(value) if isinstance(value, list) else value
            for value in (item["before"], item["after"])
        )
        print(f"  {_FIELDS[item['field']]} · {before} → {after}")
    if not data["changes"]:
        print("Nenhuma mudança na equipe.")
    print("Equipe revisada salva." if data["saved_team"] else "Prévia da equipe.")
