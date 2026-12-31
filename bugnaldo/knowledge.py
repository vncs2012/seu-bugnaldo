"""Seleção local de notas que a equipe autorizou para um papel."""

import re
from pathlib import Path

from . import planning, symbols, vocabulary
from .workspace import SECRET, clean

_MAX_RESULTS = 12
_MAX_EXCERPT = 360
_MAX_LIMIT = 65536
_STOP_WORDS = frozenset(
    """
    a ao aos aquela aquele as com como da das de dela dele do dos e ela ele em entre
    essa esse esta este eu foi ha isso me na nas no nos o os ou para pela pelas pelo
    pelos por qual quando que quem se sem ser seu sua tem um uma voce
    ajustar analisar atualizar conferir corrigir examinar identificar implementar investigar
    mostrar pesquisar procurar refatorar revisar verificar funciona funcionamento
    """.split()
)
_WORD = re.compile(r"[^\W_]+")
_VERB = re.compile(r"^(?:corrij[ae]|analis[ea]|revis[ea]|verifiqu[ea]|busqu[ea]|liste)\s+")


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("oes"):
        return word[:-3] + "ao"
    if len(word) > 4 and word.endswith("s"):
        return word[:-1]
    return word


def _terms(value: str) -> set[str]:
    return {_stem(word) for word in _WORD.findall(value) if len(word) > 1 and word not in _STOP_WORDS}


def _role(team: dict, role: str) -> None:
    if not any(profile["id"] == role for profile in team["roles"]):
        raise ValueError("O papel indicado não pertence à equipe.")


def _check_limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= _MAX_LIMIT:
        raise ValueError("O limite deve estar entre 1 e 65536 bytes.")


def _snippet(lines: list[str], line: int, offset: int) -> tuple[str, int, int]:
    text = lines[line].strip()
    first = last = line
    offset -= len(lines[line]) - len(lines[line].lstrip())
    if len(text) > _MAX_EXCERPT:
        start = min(max(0, offset - _MAX_EXCERPT // 3), len(text) - _MAX_EXCERPT + 1)
        prefix = "…" if start else ""
        available = _MAX_EXCERPT - len(prefix)
        tail = text[start:]
        text = prefix + (tail if len(tail) <= available else tail[: available - 1] + "…")
    for neighbor in (line - 1, line + 1):
        if not 0 <= neighbor < len(lines):
            continue
        sentence = lines[neighbor].strip()
        if sentence and len(text) + len(sentence) < _MAX_EXCERPT:
            if neighbor < line:
                text, first = sentence + "\n" + text, neighbor
            else:
                text, last = text + "\n" + sentence, neighbor
    safe = "".join(char if char.isprintable() or char == "\n" else " " for char in text)
    return safe, first + 1, last + 1


def _candidates(note: str, path: str, topic: str, terms: set[str], phrase: str) -> list[tuple]:
    lines = note.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    title_matches = terms & _terms(planning._normalized(topic + " " + path))
    phrase_pattern = re.compile(r"\b" + re.escape(phrase) + r"\b") if len(terms) > 1 else None
    ranks = []
    for index, line in enumerate(lines):
        folded = planning._normalized(line)
        matching_words = [word for word in _WORD.finditer(folded) if _stem(word[0]) in terms]
        if not matching_words:
            continue
        matches = {_stem(word[0]) for word in matching_words}
        phrase_match = bool(phrase_pattern and phrase_pattern.search(folded))
        score = (len(matches), phrase_match, len(title_matches))
        ranks.append((tuple(-value for value in score), index, matching_words[0].start()))

    picked = []
    covered = set()
    for rank, index, offset in sorted(ranks):
        if index + 1 in covered:
            continue
        text, start, end = _snippet(lines, index, offset)
        span = set(range(start, end + 1))
        if span & covered:
            text, start, end = _snippet([lines[index]], 0, offset)
            start = end = index + 1
            span = {start}
        picked.append((rank, path, start, end, topic, text))
        covered.update(span)
        if len(picked) > _MAX_RESULTS:
            break
    return picked


def excerpts(repo: Path, team: dict, role: str, query: str, *, limit: int = 2000) -> dict:
    """Retorna trechos em um objeto JSON compacto limitado em bytes UTF-8."""
    _role(team, role)
    _check_limit(limit)
    if not isinstance(query, str):
        raise ValueError("A consulta deve ser um texto.")

    allowed = {}
    for source in team["knowledge"]:
        if role in source["roles"]:
            allowed.setdefault(source["path"], source["topic"])

    result = {
        "sources": [],
        "reads": 0,
        "sources_omitted": len(allowed),
        "truncated": False,
        "incomplete": False,
    }
    if planning._bytes(result) > limit:
        raise ValueError("O limite não comporta os campos mínimos da busca.")

    phrase = _VERB.sub("", planning._normalized(query[:4096])).strip()
    terms = _terms(phrase)
    candidates = []
    notes = []
    use_terms = any(role in v["roles"] for v in team.get("vocabulary", []))
    incomplete = False
    reads = 0
    if terms:
        for path, topic in allowed.items():
            try:
                parts = planning._note_path(path)
                if not path.isprintable() or SECRET.search(path) or symbols._config_path(parts):
                    raise ValueError("Caminho de configuração.")
                reads += 1
                note = planning._read_note(repo, parts)
                if SECRET.search(note):
                    raise ValueError("Possível credencial.")
            except (OSError, ValueError):
                incomplete = True
                continue
            topic = (
                "[tópico omitido]"
                if SECRET.search(topic) or not topic.isprintable()
                else planning._safe_text(topic)
            )
            if use_terms:
                notes.append({"path": path, "topic": topic, "text": note})
            else:
                candidates.extend(_candidates(note, path, topic, terms, phrase))

    result["reads"] = reads
    result["incomplete"] = incomplete
    try:
        match = vocabulary.resolve(repo, team, role, query, notes) if use_terms else None
    except vocabulary.ConfirmationRequired:
        result.update(needs_confirmation=True, incomplete=True)
    else:
        if match:
            candidates.append(
                ((), match["path"], match["start_line"], match["end_line"], match["topic"], match["text"])
            )
        elif use_terms:
            for note in notes:
                candidates.extend(_candidates(note["text"], note["path"], note["topic"], terms, phrase))
            if not candidates:
                result["needs_confirmation"] = True
    if planning._bytes(result) > limit:
        raise ValueError("O limite não comporta os contadores da busca.")
    for _, path, start, end, topic, snippet in sorted(candidates):
        if len(result["sources"]) >= _MAX_RESULTS:
            result["truncated"] = True
            break
        entry = {"path": path, "topic": topic, "text": snippet, "start_line": start, "end_line": end}
        result["sources"].append(entry)
        if planning._bytes(result) > limit:
            result["sources"].pop()
            result["truncated"] = True
    result["sources_omitted"] -= len({entry["path"] for entry in result["sources"]})
    result["incomplete"] |= bool(candidates and not result["sources"])
    return result


def add_parser(actions, command) -> None:
    search = command(actions, "search", "Buscar trechos nas notas autorizadas do papel")
    search.add_argument("--query", required=True, help="termos da consulta")
    impact = command(actions, "impact", "Localizar símbolos nos arquivos de código indicados")
    impact.add_argument("--symbol", required=True, help="nome exato ou qualificado do símbolo")
    impact.add_argument(
        "--file", type=Path, action="append", required=True, help="arquivo relativo ao projeto, repetível"
    )
    for parser in (search, impact):
        parser.add_argument("--team", type=Path, required=True, help="equipe salva pelo Bugnaldo")
        parser.add_argument("--role", required=True, help="papel da equipe")
        parser.add_argument("--limit", type=int, default=2000, help="limite em bytes UTF-8 do resultado")


def run(args, repo: Path, team: dict) -> dict:
    if args.command == "search":
        return excerpts(repo, team, args.role, clean(args.query, 500), limit=args.limit)
    _role(team, args.role)
    _check_limit(args.limit)
    return symbols.impact(repo, args.file, clean(args.symbol, 200), args.limit)


def human(data: dict) -> None:
    if "sources" in data:
        for entry in data["sources"]:
            print(f"{entry['path']}:{entry['start_line']}–{entry['end_line']} · {entry['topic']}")
            print(entry["text"])
        if not data["sources"]:
            print("Nenhum trecho selecionado.")
        print(f"Leituras · {data['reads']} | Notas sem trecho · {data['sources_omitted']}")
        if data.get("needs_confirmation"):
            print(vocabulary.ConfirmationRequired())
        elif data["incomplete"]:
            print("A busca ficou incompleta por restrição de leitura ou de tamanho.")
        if data["truncated"]:
            print("Há trechos adicionais fora do resultado.")
        return
    for field, label in (
        ("definitions", "Definição"),
        ("relationships", "Relação sintática"),
        ("references", "Referência"),
    ):
        for entry in data[field]:
            print(f"{label} · {entry['path']}:{entry['line']} · {entry['kind']}")
    print(
        f"Leituras · {data['reads']} | Arquivos omitidos · {data['files_omitted']}"
        f" | Ocorrências omitidas · {data['findings_omitted']}"
    )
