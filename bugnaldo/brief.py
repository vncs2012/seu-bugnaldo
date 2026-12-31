"""Combina missão, referências e memória em um único orçamento UTF-8."""

from pathlib import Path

from . import planning
from .workspace import clean


def options(parser):
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--focus",
        nargs="?",
        const="",
        default=None,
        metavar="CONSULTA",
        help="selecionar trechos por consulta ou pelo objetivo se não houver argumento",
    )
    selection.add_argument(
        "--auto-context",
        dest="focus",
        action="store_const",
        const=True,
        help="comparar notas integrais com trechos relevantes à tarefa e aos critérios",
    )
    parser.add_argument("--memory", type=Path, help="arquivo externo com aprendizados aprovados")


def context(team, plan, role, repo, limit, *, focus=None, store=None, checklist=None, audit_in_budget=True):
    if focus is True:
        from .optimize import context as optimized

        return optimized(
            team, plan, role, repo, limit, store=store, checklist=checklist, audit_in_budget=audit_in_budget
        )
    # O caminho compatível mantém a forma e as regras de corte da versão 0.2.
    base = team if focus is None else dict(team, knowledge=[])
    block = planning.context(base, plan, role, repo, limit)
    query = clean(focus or plan["task"], 2000)
    if checklist is not None:
        block["checklist"] = checklist
    if store is not None:
        block.update(memory=[], memory_omitted=0, memory_stale=0)
    if focus is not None:
        from .knowledge import excerpts

        # A busca não precisa conhecer o restante da missão ou ler as fontes duas vezes.
        block.update(selection="focused", more_matches=False)
        available = limit - planning._bytes(block)
        if available < 120:
            raise ValueError("Amplie o limite para incluir os trechos e suas referências.")
        found = excerpts(repo, team, role, query, limit=available)
        if found.get("needs_confirmation"):
            from .vocabulary import ConfirmationRequired

            raise ConfirmationRequired()
        for key in ("reads", "sources", "sources_omitted"):
            block[key] = found[key]
        block["truncated"] |= found["incomplete"]
        block["more_matches"] = found["truncated"]
    if store is not None:
        from .memory import recall

        available = limit - planning._bytes(block) - 16
        if available < 2:
            raise ValueError("Amplie o limite para consultar a memória.")
        facts = recall(repo, team, role, query, store, limit=min(1200, available))
        block.update(memory=facts["items"], memory_omitted=facts["omitted"], memory_stale=facts["stale"])
    if planning._bytes(block) > limit:
        raise ValueError("O conjunto de referências ultrapassa o limite do contexto.")
    return block
