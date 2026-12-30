"""Aprendizagem local, revisável e limitada às fontes autorizadas."""

import hashlib
import json
import os
import re
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path

from . import orchestration, planning, revision
from .team import slug
from .workspace import LIMIT, SECRET, _unique, clean, external, project_id

_PROPOSAL = "bugnaldo-memory-proposal-v1"
_STORE = "bugnaldo-memory-store-v1"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_STOP = set("a as ao aos com da das de do dos e em na nas no nos o os ou para por que se um uma".split())
_CONFIG = re.compile(r"(?:^|[_.-])(?:config|settings?|env|netrc|npmrc|pypirc|kubeconfig)(?:$|[_.-])", re.I)
_DIRECTORY = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0)


def add_parser(actions, command):
    root = actions.add_parser("memory", help="Propor, aprovar e consultar aprendizado de execução")
    subs = root.add_subparsers(dest="operation", required=True)
    for name, desc in (
        ("propose", "Preparar uma proposta escrita a partir de um relato válido"),
        ("approve", "Confirmar e gravar uma proposta revisada"),
        ("recall", "Consultar aprendizado válido de um papel"),
    ):
        p = command(subs, name, desc)
        p.add_argument("--team", type=Path, required=True, help="equipe salva")
        if name == "propose":
            p.add_argument("--state", type=Path, required=True)
            p.add_argument("--step", required=True, help="ID de uma etapa com relato positivo")
            p.add_argument("--text", required=True, help="aprendizado redigido para revisão")
            p.add_argument(
                "--file", action="append", default=[], help="arquivo relativo de referência, repetível"
            )
            p.add_argument("--out", type=Path, required=True, help="nova proposta fora do projeto")
        else:
            p.add_argument(
                "--store", type=Path, required=True, help="arquivo privado de memória fora do projeto"
            )
            if name == "approve":
                p.add_argument("--proposal", type=Path, required=True)
            else:
                p.add_argument("--role", required=True)
                p.add_argument("--query", required=True)
                p.add_argument(
                    "--limit", type=int, default=1200, help="limite em bytes UTF-8 da lista de resultados"
                )


@contextmanager
def _directory(path):
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd:
        raise ValueError("A memória local requer leitura POSIX sem seguir links.")
    fd = os.open("/", _DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(part, _DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _protected(path):
    with _directory(path.parent) as fd:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError("Escolha uma pasta existente de sua propriedade sem escrita por terceiros.")
        yield fd


@contextmanager
def _locked(path, *, write):
    import fcntl

    with _protected(path) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        yield fd


def _external(path, repo, home=None):
    path = external(path, repo)
    if _CONFIG.search(path.name):
        raise ValueError("Use um arquivo separado das configurações.")
    if any(
        part.casefold() in {".git", ".agents", ".codex", ".aws", ".ssh", ".gnupg", ".config"}
        or planning._SENSITIVE_PATH.search(part)
        for part in path.parts
    ) or (home is not None and path.is_relative_to(home.resolve())):
        raise ValueError("Separe a memória dos catálogos e das configurações.")
    if any((parent / ".seu-bugnaldo-publico.json").exists() for parent in path.parents):
        raise ValueError("Separe a memória dos catálogos gerenciados.")
    return path


def _file_info(fd, name, *, private):
    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Use arquivos regulares e independentes, sem links.")
    if private and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ValueError("Use arquivos privados de sua propriedade, com permissões 0600.")
    return info


def _version(info):
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


class _Changed(ValueError):
    pass


def _read(fd, name, *, private, limit=LIMIT):
    before = _file_info(fd, name, private=private)
    if before.st_size > limit:
        raise ValueError("Arquivo acima do limite de leitura.")
    file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(file, "rb") as stream:
        if _version(os.fstat(file)) != _version(before):
            raise _Changed("O arquivo mudou durante a leitura.")
        raw = stream.read(limit + 1)
        if _version(os.fstat(file)) != _version(before) or _version(
            _file_info(fd, name, private=private)
        ) != _version(before):
            raise _Changed("O arquivo mudou durante a leitura.")
    if len(raw) > limit:
        raise ValueError("Arquivo acima do limite de leitura.")
    return raw, before


def _load(fd, name):
    # Uma aprovação concorrente pode substituir o arquivo entre stat e open.
    for attempt in range(3):
        try:
            raw, info = _read(fd, name, private=True)
            break
        except _Changed:
            if attempt == 2:
                raise
    try:
        data = json.loads(raw.decode(), object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("Use um arquivo JSON válido da memória ou da execução.") from None
    if not isinstance(data, dict):
        raise ValueError("Esperava um objeto JSON.")
    return data, info


def _save(fd, name, data, *, previous=None):
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    if len(raw) > LIMIT:
        raise ValueError("A memória excede 512 KiB. Revise as entradas ou escolha outro arquivo.")
    tmp = ".bugnaldo-memory-" + secrets.token_hex(12)
    file = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
    try:
        with os.fdopen(file, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if previous is None:
            try:
                os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            except FileExistsError:
                raise ValueError("A saída já existe.") from None
        else:
            if _version(_file_info(fd, name, private=True)) != _version(previous):
                raise ValueError("A memória mudou durante a gravação.")
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        if previous is None:
            os.unlink(tmp, dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(tmp, dir_fd=fd)
        except FileNotFoundError:
            pass


def _text(value, limit):
    value = clean(value, limit)
    if planning._SECRET.search(value):
        raise ValueError("Remova possíveis credenciais da entrada.")
    return value


def _profile(repo, team, role):
    role = slug(role)
    if team["project"] != project_id(repo) or not any(item["id"] == role for item in team["roles"]):
        raise ValueError("Papel ou equipe não pertence a este checkout.")
    return {
        "project": team["project"],
        "team": revision.team_identity(team),
        "role": role,
    }


def _paths(repo, names, denied):
    if not isinstance(names, list) or len(names) > 64 or any(not isinstance(name, str) for name in names):
        raise ValueError("Use até 64 caminhos de arquivo como referência.")
    if any(name in denied for name in names):
        raise ValueError("Há uma fonte fora das permissões deste papel.")
    for name in names:
        if any(_CONFIG.search(part) or planning._SENSITIVE_PATH.search(part) for part in name.split("/")):
            raise ValueError("Use arquivos de referência sem configurações ou credenciais.")
    return revision.validate_scope(repo, names)


def _anchors(repo, team, role, files, *, cache=None, note_reads=None):
    permitted = {item["path"] for item in team["knowledge"] if role in item["roles"]}
    denied = {item["path"] for item in team["knowledge"]} - permitted
    files = _paths(repo, files, denied)
    notes = _paths(repo, sorted(permitted), denied)
    for name in notes:
        planning._note_path(name)
    digests = {}
    for name in sorted(set(files) | permitted):
        if cache is not None and name in cache:
            digests[name] = cache[name]
            continue
        if note_reads is not None and name in note_reads and note_reads[name] is None:
            raise ValueError("A fonte não pôde ser lida.")
        path = repo / name
        try:
            with _directory(path.parent) as fd:
                raw, _ = _read(fd, path.name, private=False)
            value = raw.decode("utf-8")
            if "\0" in value or SECRET.search(value) or planning._SECRET.search(value):
                raise ValueError("Use referências de texto sem possíveis credenciais.")
        except (OSError, ValueError):
            if note_reads is not None and name in permitted:
                note_reads[name] = None
            raise
        if note_reads is not None and name in permitted:
            note_reads[name] = raw if len(raw) <= planning._MAX_NOTE_SIZE else None
        digests[name] = hashlib.sha256(raw).hexdigest()
        if cache is not None:
            cache[name] = digests[name]
    return digests


def _propose(a, repo, team, state_path, out):
    with _locked(state_path, write=False) as fd:
        state, _ = _load(fd, state_path.name)
    _, layout = orchestration.restore(team, state)
    step = layout.get(a.step)
    if step is None or state["steps"][a.step]["status"] != "passed":
        raise ValueError("Escolha uma etapa com relato positivo registrado.")
    role = step["role"]
    scope = state["request"]["scope"]
    files = a.file or scope
    if not files:
        raise ValueError("Informe ao menos um arquivo de referência com --file.")
    permitted = {item["path"] for item in team["knowledge"] if role in item["roles"]}
    denied = {item["path"] for item in team["knowledge"]} - permitted
    _paths(repo, scope, denied)
    refs = _anchors(repo, team, role, files)
    row = state["steps"][a.step]
    current = revision.snapshot(repo, scope)
    if current != state["snapshot"] or row["revision"] != current["revision"]:
        raise ValueError("O relato pertence a outra revisão. Registre um relato válido nesta revisão.")
    entry = {
        "type": _PROPOSAL,
        **_profile(repo, team, role),
        "text": _text(a.text, 500),
        "files": sorted(set(files)),
        "anchors": refs,
        "source": {
            "step": a.step,
            "revision": row["revision"],
            "report": revision.digest(
                [state["contract"], a.step, row["instance"], orchestration.checked_result(row["result"])]
            ),
        },
    }
    entry["id"] = revision.digest(entry)
    with _locked(out, write=True) as fd:
        _save(fd, out.name, entry)
    return {"operation": "propose", "proposal": entry}


def _is_digest(value):
    return isinstance(value, str) and bool(_DIGEST.fullmatch(value))


def _validate(entry):
    fields = {"type", "project", "team", "role", "text", "files", "anchors", "source", "id"}
    if not isinstance(entry, dict) or entry.keys() != fields or entry["type"] != _PROPOSAL:
        raise ValueError("Formato de proposta inválido.")
    source = entry["source"]
    files, anchors = entry["files"], entry["anchors"]
    if (
        not isinstance(entry["project"], str)
        or not re.fullmatch(r"[0-9a-f]{12}", entry["project"])
        or not _is_digest(entry["team"])
        or not slug(entry["role"])
        or _text(entry["text"], 500) != entry["text"]
        or not isinstance(source, dict)
        or source.keys() != {"step", "revision", "report"}
        or not isinstance(source["step"], str)
        or not re.fullmatch(r"s[1-9][0-9]{0,2}", source["step"])
        or not _is_digest(source["revision"])
        or not _is_digest(source["report"])
        or not isinstance(files, list)
        or not 1 <= len(files) <= 64
        or any(not isinstance(name, str) for name in files)
        or files != sorted(set(files))
        or not isinstance(anchors, dict)
        or not 1 <= len(anchors) <= 128
        or not set(files) <= anchors.keys()
        or any(not _is_digest(value) for value in anchors.values())
        or entry["id"] != revision.digest({k: v for k, v in entry.items() if k != "id"})
    ):
        raise ValueError("Campos de proposta inválidos.")
    return entry


def _store(fd, name, *, create):
    try:
        data, info = _load(fd, name)
    except FileNotFoundError:
        if create:
            return {"type": _STORE, "entries": []}, None
        raise ValueError("Informe um arquivo de memória existente.") from None
    if data.keys() != {"type", "entries"} or data["type"] != _STORE or not isinstance(data["entries"], list):
        raise ValueError("O destino já existe e não é um arquivo de memória compatível.")
    for entry in data["entries"]:
        _validate(entry)
    if len({entry["id"] for entry in data["entries"]}) != len(data["entries"]):
        raise ValueError("O arquivo de memória contém registros repetidos.")
    return data, info


def _approve(repo, team, proposal, store):
    with _locked(proposal, write=False) as fd:
        entry = _validate(_load(fd, proposal.name)[0])
    profile = _profile(repo, team, entry["role"])
    with _locked(store, write=True) as fd:
        if (
            any(entry[key] != value for key, value in profile.items())
            or _anchors(repo, team, entry["role"], entry["files"]) != entry["anchors"]
        ):
            raise ValueError("A equipe ou as referências mudaram. Prepare uma proposta atualizada.")
        data, info = _store(fd, store.name, create=True)
        if any(item["id"] == entry["id"] for item in data["entries"]):
            return {"operation": "approve", "id": entry["id"], "added": False}
        data["entries"].append(entry)
        _save(fd, store.name, data, previous=info)
    return {"operation": "approve", "id": entry["id"], "added": True}


def _words(value):
    return set(re.findall(r"[^\W_]+", planning._normalized(value))) - _STOP


def recall(repo, team, role, query, store, *, limit=1200, note_reads=None):
    """Devolve aprendizado do papel dentro de um limite para a lista JSON."""
    if type(limit) is not int or not 2 <= limit <= 65536:
        raise ValueError("Use um limite de memória de 2 a 65536 bytes.")
    terms = _words(_text(query, 2000))
    profile = _profile(repo, team, role)
    path = _external(store, repo)
    # A leitura do arquivo atômico não disputa o lock de execução do diretório.
    with _protected(path) as fd:
        data, _ = _store(fd, path.name, create=False)
    ranked = []
    # Leituras compartilhadas entre propostas só valem nesta consulta e neste papel.
    cache = {}
    stale = 0
    for entry in data["entries"]:
        if any(entry[key] != value for key, value in profile.items()):
            continue
        score = len(terms & _words(entry["text"]))
        if not score:
            continue
        try:
            current = _anchors(repo, team, role, entry["files"], cache=cache, note_reads=note_reads)
        except (OSError, ValueError):
            stale += 1
            continue
        if current != entry["anchors"]:
            stale += 1
            continue
        ranked.append((score, len(ranked), entry))
    items = []
    for _, _, entry in sorted(ranked, reverse=True):
        item = {key: entry[key] for key in ("id", "text", "source")}
        if planning._bytes([*items, item]) <= limit:
            items.append(item)
    return {"operation": "recall", "items": items, "stale": stale, "omitted": len(ranked) - len(items)}


def run(a, repo, home, team):
    if a.operation == "propose":
        return _propose(a, repo, team, _external(a.state, repo, home), _external(a.out, repo, home))
    store = _external(a.store, repo, home)
    if a.operation == "approve":
        return _approve(repo, team, _external(a.proposal, repo, home), store)
    return recall(repo, team, a.role, a.query, store, limit=a.limit)


def human(data):
    if data["operation"] == "propose":
        proposal = data["proposal"]
        print("Proposta gravada ·", proposal["id"])
        print("Papel ·", proposal["role"], "· etapa", proposal["source"]["step"])
        print("Revisão do relato ·", proposal["source"]["revision"])
        print("Identificador do relato ·", proposal["source"]["report"])
        print("Referências verificadas ·", ", ".join(proposal["anchors"]))
        print(proposal["text"])
        print("Revise o texto e as referências. Confirme a proposta com memory approve.")
    elif data["operation"] == "approve":
        print("Aprendizado gravado ·" if data["added"] else "Aprendizado já gravado ·", data["id"])
    else:
        for item in data["items"]:
            print(item["text"], "· etapa", item["source"]["step"], "·", item["source"]["revision"][:12])
        if not data["items"]:
            print("Nenhum aprendizado aplicável.")
        if data["stale"] or data["omitted"]:
            print("Desatualizados ·", data["stale"], "· fora do limite ·", data["omitted"])
