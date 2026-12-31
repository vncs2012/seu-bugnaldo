"""Vínculos explícitos entre a linguagem da equipe e trechos de notas autorizadas."""

import hashlib
import re
from pathlib import Path

from . import planning, symbols
from .workspace import SECRET, clean, project_id

_SKIP = frozenset(
    """a ai ao aos as antes com como consigo da das de dessa desse do dos dois e ela ele em
    essa esse esta eu fazer ha isso ja me meu minha na nas nem no nos nesse o os ou para
    pelo pela pode posso por preciso qual quando que quero se sem sendo seu sua tem um uma
    uns umas varias varios junto outro outros""".split()
)
_UNCERTAIN = re.compile(
    r"\b(?:ou|versus|vs|exceto|mas|desconsider\w*|ignor\w*|esquec\w*|dispens\w*|descart\w*|"
    r"deixe de lado|deixa pra la|em vez|no lugar|nunca|exemplo|citacao|nao|menos|talvez|"
    r"duvida|entre|apenas|so)\b"
)
_REQUEST = re.compile(
    r"^(?:como|quando|qual|quais|onde|por que|posso|podemos|pode|preciso|quero|gostaria|"
    r"consigo|da para|e possivel|consegue|pretendo|devemos)\b"
)
_FIELDS = {"path", "roles", "line", "phrase", "sha256", "confirmed"}


class ConfirmationRequired(ValueError):
    def __init__(self):
        super().__init__("Confirme a intenção e a referência vigente antes de usar o vocabulário.")


def _normalize(text):
    return " ".join(re.findall(r"[a-z0-9]+", planning._normalized(text)))


def _words(normalized):
    result = set()
    for word in normalized.split():
        if len(word) < 3 or word in _SKIP:
            continue
        if len(word) > 4:
            if word.endswith("oes"):
                word = word[:-3] + "ao"
            elif word.endswith("s"):
                word = word[:-1]
        result.add(word)
    return result


def _phrase(value):
    text = clean(value, 160)
    norm = _normalize(text)
    if len(_words(norm)) < 2 or _UNCERTAIN.search(norm) or re.search(r"[/;|+]", text):
        raise ValueError("Confirme uma expressão inequívoca com pelo menos dois termos distintos.")
    return text


def _parts(path):
    parts = planning._note_path(clean(path))
    if symbols._config_path(parts):
        raise ValueError("Escolha uma nota de referência fora das configurações.")
    return parts


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _usable(paragraph):
    return len(paragraph) <= 360 and all(c.isprintable() or c in "\n\t" for c in paragraph)


def _paragraphs(text):
    lines = re.split(r"\r\n|\r|\n", text)
    start = 0
    for end, line in enumerate([*lines, ""]):
        if line.strip():
            continue
        if start < end:
            yield start + 1, end, "\n".join(lines[start:end])
        start = end + 1


def confirm(repo, path, roles, value):
    """Só a entrevista e a revisão explícita podem criar ou substituir um vínculo."""
    path = Path(path).as_posix()
    text = planning._read_note(repo, _parts(path))
    if SECRET.search(text):
        raise ValueError("Use apenas uma nota sanitizada.")
    paragraphs = list(_paragraphs(text))
    result = []
    for item in clean(value, 2000).split("|"):
        number, sep, raw = item.strip().partition(":")
        if sep and (not re.fullmatch(r"[1-9][0-9]{0,4}", number.strip())):
            raise ValueError("Use linha:expressão, com linhas a partir de 1.")
        matches = [p for p in paragraphs if not sep or p[0] <= int(number) <= p[1]]
        if len(matches) != 1 or not _usable(matches[0][2]):
            raise ValueError("Indique a linha de um parágrafo de até 360 caracteres na nota.")
        entry = {
            "path": path,
            "roles": list(dict.fromkeys(roles)),
            "line": matches[0][0],
            "phrase": _phrase(raw if sep else number),
            "sha256": _digest(text),
            "confirmed": True,
        }
        if entry not in result:
            result.append(entry)
    if len(result) > 64:
        raise ValueError("Confirme até 64 expressões por equipe.")
    return result


def validate(entries, sources):
    """Revalidar a estrutura sem abrir notas ou estender os leitores originais."""
    if not isinstance(entries, list) or len(entries) > 64:
        raise ValueError("Esperava uma lista de até 64 expressões confirmadas.")
    permitted = {(s["path"], r) for s in sources for r in s["roles"]}
    for item in entries:
        if not isinstance(item, dict) or set(item) != _FIELDS:
            raise ValueError("Vínculo de vocabulário inválido.")
        _parts(item["path"])
        _phrase(item["phrase"])
        roles = item["roles"]
        if (
            item["confirmed"] is not True
            or type(item["line"]) is not int or not 1 <= item["line"] <= 99999
            or not isinstance(item["sha256"], str) or not re.fullmatch("[a-f0-9]{64}", item["sha256"])
            or not isinstance(roles, list) or not 1 <= len(roles) <= 64
            or not all(isinstance(r, str) and (item["path"], r) in permitted for r in roles)
        ):
            raise ValueError("Revise a confirmação, a referência e os papéis do vocabulário.")
    return entries


def remove(team, role, path=None):
    remaining = []
    for entry in team.get("vocabulary", []):
        if path is None or entry["path"] == path:
            entry = dict(entry, roles=[r for r in entry["roles"] if r != role])
        if entry["roles"]:
            remaining.append(entry)
    if remaining:
        team["vocabulary"] = remaining
    else:
        team.pop("vocabulary", None)


def resolve(repo, team, role, query, notes):
    """Retorna só o trecho autorizado. Uma pista forte e insegura exige confirmação."""
    if not any(role in entry["roles"] for entry in team.get("vocabulary", [])):
        return None
    if team["project"] != project_id(repo):
        raise ValueError("Essa equipe pertence a outro checkout.")
    normalized = _normalize(query)
    terms = _words(normalized)
    targets = set()
    matched_phrases = set()
    possible = set()
    for entry in team["vocabulary"]:
        if role not in entry["roles"] or entry["confirmed"] is not True:
            continue
        phrase = _normalize(entry["phrase"])
        words = _words(phrase)
        hits = len(words & terms)
        if hits < 2 or 2 * hits < len(words):
            continue
        target = (entry["path"], entry["line"], entry["sha256"])
        possible.add(target)
        if _UNCERTAIN.search(normalized) or re.search(r"[/;|+]", query):
            raise ConfirmationRequired()
        if 2 * hits < len(terms):
            continue
        if normalized != phrase and not _REQUEST.match(normalized):
            raise ConfirmationRequired()
        targets.add(target)
        matched_phrases.add(phrase)
    if len(possible) > 1:
        raise ConfirmationRequired()
    if not targets:
        return None
    path, line, signature = targets.pop()
    note = next((n for n in notes if n["path"] == path), None)
    if note is None or _digest(note["text"]) != signature:
        raise ConfirmationRequired()
    result = None
    # Uma segunda referência literal pode indicar que a expressão mudou de sentido.
    # Inspecione somente os textos que a própria busca já leu para este papel.
    for source in notes:
        for start, end, text in _paragraphs(source["text"]):
            if source["path"] == path and start == line:
                if _usable(text):
                    result = dict(note, text=text, start_line=start, end_line=end)
                continue
            folded = " " + _normalize(text) + " "
            if any(f" {phrase} " in folded for phrase in matched_phrases):
                raise ConfirmationRequired()
    if result is None:
        raise ConfirmationRequired()
    return result
