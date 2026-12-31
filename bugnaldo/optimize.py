"""Compara duas seleções de conhecimento a partir da mesma leitura local."""

import re

from . import knowledge, planning, symbols, vocabulary
from .workspace import SECRET, clean

# Preserve integralmente notas com sinais de normas ou estruturas em que um fragmento
# pode perder significado. Regras e instruções da equipe já são campos separados.
_NORMATIVE = re.compile(
    r"\b(?:nao|nunca|sempre|deve\w*|obrigatori\w*|proibid\w*|"
    r"restric\w*|regras?|politicas?|instruc\w*|somente|apenas|precisa\w*|exceto|"
    r"must|never|always|required|only|shall|unless|prohibit\w*|restrictions?|rules?|polic(?:y|ies)|instructions?)\b"
)
_FENCE = re.compile(r"^ *(```|~~~)", re.MULTILINE)
_LIST = re.compile(r"^ *([-*+]|\d+[.)])\s", re.MULTILINE)


def _notes(repo, team, role, prior_reads):
    topics = {}
    for source in team["knowledge"]:
        if role in source["roles"]:
            topics.setdefault(source["path"], source["topic"])

    notes = []
    reads = 0
    for path, topic in topics.items():
        try:
            parts = planning._note_path(path)
            if not path.isprintable() or SECRET.search(path) or symbols._config_path(parts):
                continue
            reads += 1
            if path in prior_reads:
                raw = prior_reads[path]
                if raw is None or len(raw) > planning._MAX_NOTE_SIZE:
                    continue
                note = raw.decode("utf-8")
            else:
                note = planning._read_note(repo, parts)
            if SECRET.search(note):
                continue
        except (OSError, ValueError):
            continue
        topic = (
            "[tópico omitido]"
            if SECRET.search(topic) or not topic.isprintable()
            else planning._safe_text(topic)
        )
        notes.append({"path": path, "topic": topic, "text": note})
    return notes, reads, len(topics)


def _passages(note, terms, confirmed_line=None):
    lines = re.split(r"\r\n|\r|\n", note["text"])
    passages = []
    matched = False
    start = 0
    for end, line in enumerate([*lines, ""]):
        if line.strip():
            continue
        if start < end:
            value = "\n".join(lines[start:end])
            folded = planning._normalized(value)
            relevant = start + 1 == confirmed_line or bool(terms & knowledge._terms(folded))
            matched |= relevant
            if relevant or _NORMATIVE.search(folded) or _LIST.search(folded):
                passages.append(dict(note, text=value, start_line=start + 1, end_line=end))
        start = end + 1
    return passages, matched


def _focused(notes, terms, match=None):
    picked = []
    matched = False
    for note in notes:
        line = match["start_line"] if match and match["path"] == note["path"] else None
        passages, note_matched = _passages(note, terms, line)
        matched |= note_matched
        heading = planning._normalized(note["path"] + " " + note["topic"])
        if (
            _NORMATIVE.search(heading)
            or _FENCE.search(note["text"])
            or (not note_matched and terms & knowledge._terms(heading))
        ):
            picked.append(note)
        elif passages:
            # A representação integral pode ser menor do que várias referências
            # ao mesmo documento. Ela também preserva todo o conteúdo.
            picked.extend(passages if planning._bytes(passages) < planning._bytes([note]) else [note])
    return picked if matched else None


def _candidate(base, notes, total, *, incomplete):
    return dict(
        base,
        sources=notes,
        sources_omitted=total - len({entry["path"] for entry in notes}),
        truncated=incomplete,
    )


def _bounded_full(block, limit, total):
    # Fallback para a interface de contexto: manter o bloco obrigatório e
    # assinalar omissões. A orquestração recusa a delegação quando incompleto.
    notes = block["sources"]
    block.update(sources=[], sources_omitted=total, truncated=True)
    if planning._bytes(block) > limit:
        raise ValueError("Amplie o limite para incluir os dados da seleção automática.")
    for note in notes:
        entry = dict(note, text="")
        block["sources"].append(entry)
        if planning._bytes(block) > limit:
            block["sources"].pop()
            break
        block["sources_omitted"] -= 1
        if planning._clip(entry, "text", note["text"], block, limit):
            break
    return block


def context(team, plan, role, repo, limit, *, store=None, checklist=None, audit_in_budget=True):
    base = planning.context(dict(team, knowledge=[]), plan, role, repo, limit)
    if checklist is not None:
        base["checklist"] = checklist
    if base["truncated"] or planning._bytes(base) > limit:
        raise ValueError("O limite não comporta a missão, o objetivo, os critérios e as regras do papel.")

    query = " ".join([clean(plan["task"], 2000), *plan["acceptance"]])
    terms = knowledge._terms(planning._normalized(query))
    prior_reads = {}
    if store is not None:
        from .memory import recall

        # O conteúdo recuperado entra nos dois candidatos antes da comparação.
        facts = recall(repo, team, role, query[:2000], store, note_reads=prior_reads)
        base.update(memory=facts["items"], memory_omitted=facts["omitted"], memory_stale=facts["stale"])

    notes, reads, total = _notes(repo, team, role, prior_reads)
    base["reads"] = reads
    incomplete = len(notes) < total
    full = _candidate(base, notes, total, incomplete=incomplete)
    # O aceite continua na busca literal. Só o pedido pode ativar uma expressão confirmada.
    match = vocabulary.resolve(repo, team, role, plan["task"], notes)
    selected = _focused(notes, terms, match)
    focused = None if selected is None else _candidate(base, selected, total, incomplete=incomplete)
    full_bytes = planning._bytes(full)
    focused_bytes = planning._bytes(focused) if focused is not None else None
    audit = {"full_bytes": full_bytes, "focused_bytes": focused_bytes}

    if incomplete:
        reason = "incomplete_sources"
    elif focused is None:
        reason = "no_match"
    elif focused_bytes >= full_bytes:
        reason = "no_savings"
    else:
        metadata = {"selection": "focused", "optimization": dict(audit, reason="smaller")}
        measured_bytes = planning._bytes(dict(focused, **metadata)) if audit_in_budget else focused_bytes
        if measured_bytes <= limit:
            return dict(focused, **metadata)
        reason = "focused_over_limit"

    metadata = {"selection": "full", "optimization": dict(audit, reason=reason)}
    if audit_in_budget:
        full.update(metadata)
    if planning._bytes(full) > limit:
        full = _bounded_full(full, limit, total)
    return dict(full, **metadata)
