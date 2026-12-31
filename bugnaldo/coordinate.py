"""Agrupa chamadas independentes do coordenador sem criar processos de IA."""

import argparse
import contextlib
import io
import json
import os
import sys
from pathlib import Path

from . import agenda, coordination, run_cli, tester
from .workspace import LIMIT, _unique


def add_parser(actions):
    p = actions.add_parser(
        "coordinate", help="Receber por stdin uma rodada de orchestrate e advance independentes"
    )
    p.add_argument("--json", action="store_true", required=True, help="resposta JSON por operação")
    p.add_argument(
        "--worker-briefs", action=argparse.BooleanOptionalAction,
        help="gerar N.worker.json para delegação por referência (padrão de --prepare)",
    )
    p.add_argument("--outbox", type=Path, help="salvar recibos e pacotes em pasta privada nova")
    p.add_argument(
        "--prepare",
        action="store_true",
        help="preparar a fila privada antes de chamar o cliente, com seleção e prioridade",
    )
    p.add_argument(
        "--first-message", action="store_true", help="gerar a primeira mensagem privada junto com --prepare"
    )
    p.add_argument(
        "--reports", action="store_true", help="avançar relatos com recibos locais junto com --prepare"
    )
    p.add_argument("--selective", action="store_true", help="reduzir somente a visão do coordenador")
    p.add_argument(
        "--inline-direct",
        action="store_true",
        help="incluir até 8 KiB de pacotes diretos, inclusive código, na saída privada com --selective",
    )
    p.add_argument("--prioritize", action="store_true", help="iniciar primeiro risco alto e implementações")
    p.add_argument("--slots", type=int, choices=(0, 1, 2, 3), help="vagas disponíveis para a fila curta")
    p.add_argument("--allow-tests", action="store_true", help="permitir os --review-test explícitos")
    p.add_argument("--allow-edit", action="store_true", help="permitir reservas com --allow-edit explícito")


def _operations(stream, *, reports=False):
    raw = stream.read(LIMIT + 1)
    if len(raw.encode() if isinstance(raw, str) else raw) > LIMIT:
        raise ValueError("Entrada da coordenação maior que 512 KiB.")
    try:
        obj = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ValueError("Entrada da coordenação inválida.") from None
    key = "reports" if reports else "operations"
    if not isinstance(obj, dict) or set(obj) != {key}:
        raise ValueError(f"Forneça um objeto com {key}.")
    items = obj[key]
    if not isinstance(items, list) or not 1 <= len(items) <= 32:
        raise ValueError("Forneça de 1 a 32 operações independentes.")
    if reports:
        from .reports import operation

        return [operation(item) for item in items]
    return items


def _parse(parser, argv):
    if (
        not isinstance(argv, list)
        or not argv
        or any(not isinstance(arg, str) or "\0" in arg for arg in argv)
        or argv[0] not in ("orchestrate", "advance")
        or not any(arg == "--repo" or arg.startswith("--repo=") for arg in argv)
    ):
        raise ValueError("Cada operação requer orchestrate ou advance e --repo explícito.")
    # Uma falha de sintaxe não pode encerrar a CLI nem imprimir argumentos de outro projeto.
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        try:
            args = parser.parse_args(argv)
        except SystemExit:
            raise ValueError("Argumentos inválidos na operação.") from None
    if getattr(args, "chain", False):
        raise ValueError("Use --chain em uma chamada individual.")
    if args.command == "advance":
        tester.validate(args)
    args.json = args.compact = True
    return args


def _prepare(a, parser, operations):
    parsed = []
    states, roots, teams, catalogs = set(), set(), set(), set()
    for idx, argv in enumerate(operations):
        try:
            args = _parse(parser, argv)
            if args.allow_edit and not a.allow_edit:
                raise ValueError("Confirme --allow-edit também em coordinate.")
            if getattr(args, "review_test", None) and not a.allow_tests:
                raise ValueError("Confirme --allow-tests em coordinate.")
            root = args.repo.expanduser().resolve(strict=True)
            home = args.codex_home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
            home = home.expanduser().resolve()
            path = run_cli.state_path(args, root, home)
            if path in states or any(root.is_relative_to(r) or r.is_relative_to(root) for r in roots):
                raise ValueError("Separe estados e checkouts independentes nesta chamada.")
            states.add(path)
            roots.add(root)
            teams.add(args.team.expanduser().resolve())
            catalogs.add(home)
            parsed.append(args)
        except (ValueError, OSError, RuntimeError) as exc:
            reason = str(exc) if isinstance(exc, ValueError) else "Confira os caminhos."
            raise ValueError(f"Operação {idx} inválida. {reason}") from None
    if states & teams or any(s.is_relative_to(r) for s in states for r in roots | catalogs):
        raise ValueError("Separe os estados dos projetos, equipes e catálogos do grupo.")
    return parsed


def run(a, parser, execute, *, stream=None):
    """Cada estado conserva seu lock e seu resultado, inclusive em sucesso parcial."""
    worker_briefs = a.prepare if a.worker_briefs is None else a.worker_briefs
    if worker_briefs and not a.prepare:
        raise ValueError("Use --worker-briefs com --prepare e --outbox.")
    if (a.first_message or a.reports) and not a.prepare:
        raise ValueError("Use --first-message ou --reports com --prepare.")
    if a.prepare:
        if not a.outbox:
            raise ValueError("Use --prepare com --outbox em um diretório privado novo.")
        a.selective = a.prioritize = True
    if a.inline_direct and not (a.outbox and a.selective):
        raise ValueError("Use --inline-direct com --selective e --outbox em um canal privado.")
    if (a.slots is not None or a.selective or a.prioritize) and not a.outbox:
        raise ValueError("Use --slots, --selective ou --prioritize com --outbox.")
    if stream is None:
        stream = getattr(sys.stdin, "buffer", sys.stdin)
    parsed = _prepare(a, parser, _operations(stream, reports=a.reports))
    directory = agenda.prepare(a.outbox, parsed) if a.outbox else None
    results = []
    failed = []
    for idx, item in enumerate(parsed):
        try:
            result = coordination.compact(execute(item))
        except (ValueError, OSError) as exc:
            msg = str(exc) if isinstance(exc, ValueError) else "Confira os caminhos e as permissões."
            result = {"error": msg}
        if directory:
            try:
                agenda.save(directory, idx, result, selective=a.selective)
                if worker_briefs and result.get("reservation") and result.get("decision", {}).get("action") != "direct":
                    from .worker_brief import project
                    from .workspace import write_json

                    brief = project(result["reservation"]["packet"])
                    write_json(directory / f"{idx}.worker.json", brief, compact=True)
            except (OSError, ValueError):
                # Nunca reexecute uma operação para recompor um arquivo de saída.
                result = {"error": "Confira o estado da operação antes de retomar."}
        results.append(result)
        if "error" in result or "reservation_error" in result:
            failed.append(idx)
    if directory:
        queue = agenda.build(
            results,
            a.slots if a.slots is not None else 1,
            failed,
            prioritize_work=a.prioritize,
            selective=a.selective,
            inline_direct=a.inline_direct,
        )
        if a.prepare:
            from . import preflight

            return preflight.finish(
                directory, queue, parsed, results, first_message=a.first_message, worker_briefs=worker_briefs
            )
        return queue
    return {"results": results, "failed": failed}
