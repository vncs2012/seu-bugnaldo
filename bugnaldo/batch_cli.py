"""Interface de lotes e execução de uma rodada concorrente do Codex."""

import argparse
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import batch, policy, run_cli, usage
from .workspace import read_json

_DELIVERY = {"review", "integrate", "test", "rework", "ai-review", "ai-report", "deliver"}


def add_parser(actions, command):
    root = actions.add_parser("batch", help="Coordenar tarefas em worktrees Git isoladas")
    subs = root.add_subparsers(dest="operation", required=True)
    for name, help_text in (
        ("plan", "Conferir escopos e dependências sem criar worktrees"),
        ("start", "Criar um lote local a partir do HEAD sem alterações não commitadas"),
        ("next", "Consultar a próxima decisão sem reservar ou executar"),
        ("status", "Revalidar as worktrees e listar as vagas e os conflitos"),
        ("dispatch", "Reservar a próxima etapa de uma tarefa para o cliente"),
        ("report", "Registrar a resposta de uma instância do cliente"),
        ("retry", "Reabrir uma etapa que falhou ou foi interrompida"),
        ("codex", "Executar uma rodada em paralelo, uma etapa por tarefa pronta"),
        ("review", "Revisar os diffs locais sem executar código"),
        ("integrate", "Montar uma candidata isolada após a revisão automática"),
        ("test", "Comparar um comando na base e na candidata em cópias descartáveis"),
        ("rework", "Direcionar correções e reabrir validações afetadas"),
        ("ai-review", "Solicitar uma revisão independente da combinação testada"),
        ("ai-report", "Registrar o parecer da instância independente do cliente"),
        ("deliver", "Conferir ou exportar a candidata como patch local"),
        ("costs", "Medir consumo por tarefa, retrabalho e revisão compartilhada"),
        ("budget", "Consultar ou ajustar o orçamento de tokens de uma tarefa"),
    ):
        p = command(subs, name, help_text)
        p.add_argument("--team", type=Path, required=True, help="equipe do checkout de origem")
        if name != "plan":
            p.add_argument("--dir", type=Path, required=True, help="laboratório externo deste lote")
        if name == "budget":
            p.add_argument("--set", type=int, dest="tokens", help="novo limite total de tokens")
        if name == "plan":
            p.add_argument("--compact", action="store_true", help="omitir as linhas da previsão em JSON")
        if name in ("plan", "start"):
            policy.options(p)
            p.add_argument("--manifest", type=Path, required=True, help="JSON com a lista tasks")
            p.add_argument("--parallel", type=int, default=2, help="vagas simultâneas de 1 a 3")
            p.add_argument("--limit", type=int, default=4000, help="teto por contexto em bytes UTF-8")
        if name in ("dispatch", "report", "retry", "budget"):
            p.add_argument("--id", required=True, help="ID da tarefa no lote")
        if name in ("dispatch", "codex"):
            p.add_argument("--allow-edit", action="store_true", help="confirmar os escopos de escrita")
            p.add_argument("--full-context", action="store_true", help="desligar a seleção automática")
        if name in _DELIVERY:
            p.add_argument("--expect", help="exigir a revisão exata devolvida pela revisão do lote")
        if name == "costs":
            mode = p.add_mutually_exclusive_group()
            mode.add_argument("--compact", action="store_true", help="resumos curtos em JSON")
            mode.add_argument("--details", action="store_true", help="detalhar tentativas e revisões")
            p.add_argument(
                "--rates",
                nargs=3,
                metavar=("ENTRADA", "CACHE", "SAIDA"),
                help="tarifas por milhão na mesma moeda",
            )
        if name == "deliver":
            p.add_argument(
                "--out", type=Path, required=True, help="arquivo .patch externo à origem e ao lote"
            )
            mode = p.add_mutually_exclusive_group()
            mode.add_argument("--approve", metavar="PROPOSTA", help="gravar o patch da prévia aprovada")
            mode.add_argument("--check", action="store_true", help="conferir patch já exportado e origem")
        if name == "ai-review":
            mode = p.add_mutually_exclusive_group(required=True)
            mode.add_argument(
                "--dispatch", action="store_true", help="reservar cópia e emitir pacote para o cliente"
            )
            mode.add_argument("--allow-exec", action="store_true", help="autorizar chamada ao Codex CLI")
            mode.add_argument("--stopped", metavar="TICKET", help="encerrar uma revisão já interrompida")
            p.add_argument("--timeout", type=int, default=300, help="prazo da chamada em segundos")
        if name == "ai-report":
            run_cli.report_options(p)
        if name == "test":
            p.add_argument(
                "--allow-exec", action="store_true", help="autorizar o comando de teste em ambas as cópias"
            )
            p.add_argument("--timeout", type=int, default=120, help="prazo por execução em segundos")
            p.add_argument(
                "--diagnose", action="store_true", help="em regressão, testar também sem uma tarefa por vez"
            )
            p.add_argument("argv", nargs=argparse.REMAINDER, help="-- programa e argumentos")
        if name == "rework":
            group = p.add_mutually_exclusive_group()
            group.add_argument("--apply", action="store_true", help="reabrir etapas sem alterar o código")
            group.add_argument("--resume", action="store_true", help="concluir uma transição interrompida")
            p.add_argument("--id", action="append", help="selecionar uma tarefa, repetível")
            p.add_argument("--proposal", help="exigir a proposta exata da prévia de retrabalho")
            p.add_argument("--reason", help="explicação curta conferida pelo coordenador")
        if name == "status":
            p.add_argument("--details", action="store_true", help="incluir evidências, pastas e consumo")
        if name == "dispatch":
            run_cli.dispatch_options(p)
        if name == "report":
            run_cli.report_options(p)
        if name == "retry":
            run_cli.retry_options(p)
        if name == "codex":
            run_cli.codex_options(p)
            p.add_argument("--id", action="append", help="restringir a rodada a uma tarefa pronta, repetível")


def _lab(path, repo, home):
    root = usage.input_path(path, repo, home)
    if (
        home.resolve().is_relative_to(root)
        or repo.is_relative_to(root)
        or {".config", ".gnupg"}.intersection(root.parts)
        or any(
            (p / ".seu-bugnaldo-publico.json").exists()
            or (p / ".git").is_file()
            or (p / ".git/HEAD").is_file()
            for p in root.parents
        )
    ):
        raise ValueError("Isole o laboratório dos catálogos, configurações e checkouts.")
    return root


def _wave(a, root, repo, reservations, team, home, load_team):
    # Nenhum lock do coordenador é mantido durante uma chamada ao modelo.
    with ThreadPoolExecutor(max_workers=len(reservations)) as pool:
        futures = {
            key: pool.submit(run_cli.execute_reserved, root / "trees" / key, reservation, a.timeout)
            for key, reservation in reservations.items()
        }
        replies = {key: future.result() for key, future in futures.items()}
    results = {}
    try:
        batch.check_root(root)
        with run_cli._transaction(root / batch._INDEX):
            if team != load_team(a, repo, home):
                raise ValueError("A equipe mudou durante a rodada.")
            current = batch.Batch(repo, team, root)
            for key, reply in replies.items():
                try:
                    step = current.report(key, reply)
                except ValueError:
                    results[key] = {"outcome": "blocked", "reason": "Confira a revisão e a reserva."}
                    continue
                results[key] = {"step": step, "outcome": reply["result"]["outcome"]}
    finally:
        # Se não foi possível validar, só encerrar o ticket do próprio processo.
        # O registro de consumo continua separado de evidências aceitas.
        for key, reply in replies.items():
            if "step" not in results.get(key, {}):
                run_cli._preserve_usage(root / f"run-{key}.json", reply)
    with run_cli._transaction(root / batch._INDEX):
        summary = batch.Batch(repo, team, root).view()
    failed = any(row["outcome"] != "passed" for row in results.values())
    return dict(summary, results=results, failed=failed)


def run(a, repo, home, load_team):
    if os.name != "posix":
        raise ValueError("O coordenador requer Git e um sistema POSIX.")
    op = a.operation
    root = None if op == "plan" else _lab(a.dir, repo, home)
    if op in _DELIVERY:
        return _delivery(a, repo, root, home, load_team)
    team = load_team(a, repo, home)
    if op in ("plan", "start"):
        config = policy.load(a, repo, home, team)
        return batch.prepare(repo, team, read_json(a.manifest), a.parallel, a.limit, root, config=config)
    batch.check_root(root)
    if op == "codex" and (not a.allow_exec or not 1 <= a.timeout <= 3600):
        raise ValueError("Confirme a rodada com --allow-exec e prazo por etapa de 1 a 3600 segundos.")
    with run_cli._transaction(root / batch._INDEX):
        current = batch.Batch(repo, team, root)
        if op == "budget":
            job = current.jobs.get(a.id)
            if not job or not job.state["request"].get("policy"):
                raise ValueError("Escolha uma tarefa iniciada com reservas de tokens.")
            if a.tokens is not None:
                if a.id in current.reasons:
                    raise ValueError("A tarefa não corresponde à revisão atual.")
                policy.resize(job.state, a.tokens)
                job.save()
            return {"id": a.id, **policy.budget_report(job.state, job.plan, job.layout)}
        if op == "costs":
            from . import appraisal, costs

            return costs.summary(
                current, appraisal.records(root, current.index), details=a.details, rates=a.rates
            )
        if op == "next":
            from . import next_action

            return next_action.batch(current.view())
        if op == "status":
            view = current.view(details=a.details)
            if a.details:
                from . import appraisal, combined

                info = combined.status(root, current)
                if info:
                    view["combined"] = info
                if review := appraisal.view(appraisal.records(root, current.index)):
                    matches = bool(info and info.get("revision") == review["revision"])
                    view["ai_review"] = dict(review, current=matches)
            return view
        if op == "dispatch":
            reservation = current.reserve(
                [a.id],
                agent=a.agent,
                brief=a.brief,
                allow_edit=a.allow_edit,
                focus=None if a.full_context else True,
            )[a.id]
            return dict(reservation, id=a.id, worktree=str(current.jobs[a.id].tree))
        if op == "report":
            counts = run_cli.report_counts(a, repo, home)
            step = current.report(
                a.id,
                {
                    "counts": counts,
                    "actual_model": a.model,
                    "ticket": a.ticket,
                    "instance": a.instance,
                    "result": {"outcome": a.outcome, "summary": a.summary, "evidence": a.evidence},
                },
            )
            return dict(batch.Batch(repo, team, root).view(), recorded=step, id=a.id, outcome=a.outcome)
        if op == "retry":
            current.retry(a.id, a.step, a.stopped)
            return batch.Batch(repo, team, root).view()
        reservations = current.reserve(
            a.id or current.ready, codex=True, allow_edit=a.allow_edit, focus=None if a.full_context else True
        )
    return _wave(a, root, repo, reservations, team, home, load_team)


def _delivery(a, repo, root, home, load_team):
    from . import appraisal, combined, rework

    def refresh():
        batch.check_root(root)
        return batch.Batch(repo, load_team(a, repo, home), root)

    op = a.operation
    batch.check_root(root)
    if op == "ai-review" and a.stopped is None:
        return appraisal.start(a, repo, root, refresh)
    if op == "test":
        return combined.test(a, repo, root, refresh)
    with run_cli._transaction(root / batch._INDEX):
        if op == "deliver":
            from . import handoff

            return handoff.deliver(a, repo, root, _lab(a.out, repo, home), refresh)
        if op in ("ai-review", "ai-report"):
            return appraisal.report(a, repo, root, home, refresh())
        if op == "rework" and a.resume:
            if a.id or a.reason or a.expect or a.proposal:
                raise ValueError("Use --resume apenas para a transição já iniciada.")
            return rework.resume(repo, load_team(a, repo, home), root)
        current = refresh()
        assessment = combined.Assessment(root, current, a.expect)
        if op == "review":
            result = assessment.result()
            blocked = result["review"]["blocked"]
            combined._confirmed(refresh(), assessment.revision)
            return dict(result, status="blocked" if blocked else "reviewed", failed=blocked)
        if op == "integrate":
            return assessment.create(repo, refresh)
        rows = appraisal.records(root, current.index)
        if rows and rows[-1]["status"] == "running" and a.apply:
            raise ValueError("Conclua ou interrompa a revisão ativa antes de reabrir tarefas.")
        proposal = rework.propose(current, assessment, a.id, a.reason, appraisal.view(rows))
        combined._confirmed(refresh(), assessment.revision)
        if a.proposal is not None and a.proposal != proposal["proposal"]:
            raise ValueError("A proposta mudou. Confira as evidências em batch rework.")
        if not a.apply:
            return proposal
        return rework.apply(root, current, proposal)


def _show_result(data):
    print("Situação ·", data["status"], "· revisão", data.get("revision", ""))
    if "review" in data:
        report = data["review"]
        for item in report["files"]:
            print(
                " ",
                item["task"],
                "·",
                item["path"],
                "·",
                item["kind"],
                "+",
                item["added"],
                "−",
                item["removed"],
            )
        for item in report["findings"]:
            print(" ", item["severity"], item["task"], item["path"], item["line"] or "", "·", item["message"])
        if report["omitted"]:
            print("Achados adicionais ·", report["omitted"])
        if "combined" in data:
            print("Candidata ·", data["combined"]["worktree"])
    elif "comparison" in data:
        result = data["comparison"]
        for key in ("base", "candidate"):
            print(key, "·", result[key]["status"], result[key].get("reason", ""))
        for probe in result["probes"]:
            print("Sem", probe["without"], "·", probe["status"])
        print("Todos os comandos passaram na candidata ·", "sim" if data["tests_passed"] else "não")
    elif "reopen" in data:
        print("Proposta ·", data["proposal"])
        for key, rows in data["reopen"].items():
            print(key, "·", ", ".join(rows), "·", data["notes"].get(key, "Revalidar dependência."))
        for issue in data["issues"]:
            print(issue)
        print("Preservadas ·", ", ".join(data["preserved"]) or "nenhuma")
    else:
        print("Retomadas ·", ", ".join(data["reopened"]))


def _show_review(item):
    if "routing" in item:
        policy.human_choice(item["routing"])
    print("Parecer independente ·", item["status"], "· revisão", item["revision"])
    if item.get("current") is False:
        print("O parecer não corresponde à candidata atual.")
    if "ticket" in item:
        print("Ticket ·", item["ticket"])
    if result := item.get("result"):
        print(result["summary"])
        for line in result["evidence"]:
            print(" ", line)


def human(data):
    if "action" in data:
        from . import next_action

        return next_action.human(data)
    if "budget" in data and "packet" not in data:
        policy.human_balance(data["budget"])
        if "forecast" in data:
            policy.human_forecast(data["forecast"])
        return
    if "review_routing" in data:
        print("Parecer independente", end=" · ")
        policy.human_choice(data["review_routing"])
    if "shared_reviews" in data:
        from . import costs

        return costs.human(data)
    if "sha256" in data:
        print("Patch ·", data["status"], "·", data["out"])
        print("Revisão ·", data["revision"], "· base", data["base"])
        print("SHA-256 ·", data["sha256"], "·", data["bytes"], "bytes")
        for file in data["files"]:
            print(" ", file["kind"], file["path"])
        for item in data["warnings"]:
            print("Aviso ·", item["path"], item["message"])
        if data["omitted"]:
            print("Avisos adicionais ·", data["omitted"])
        print("Testes ·", ", ".join(item["classification"] for item in data["tests"]))
        print("Parecer ·", data["review"]["instance"], data["review"]["summary"])
        for evidence in data["review"]["evidence"]:
            print(" ", evidence)
        if data["status"] == "preview":
            print("Proposta ·", data["proposal"])
        print("Nenhuma alteração aplicada na origem.")
        return
    if "ai_review" in data:
        _show_review(data["ai_review"])
    if "packet" in data and "id" not in data:
        import json

        _show_review(data)
        print("Cópia de leitura ·", data["worktree"])
        print(json.dumps(data["packet"], ensure_ascii=False, separators=(",", ":")))
        return
    if "channel" in data and "result" in data:
        return _show_review(data)
    if "packet" in data:
        print("Tarefa ·", data["id"], "· worktree ·", data["worktree"])
        return run_cli.human(data)
    if "tasks" not in data:
        return _show_result(data)
    if "combined" in data:
        info = data["combined"]
        print("Candidata ·", info.get("worktree", "desatualizada"))
        print(
            "Comandos ·",
            info.get("commands", 0),
            "· todos passaram ·",
            "sim" if info["tests_passed"] else "não",
        )
    print("Lote ·", data["status"], "· HEAD", data["base"][:12], "· vagas", data["parallel"])
    if "running" not in data:
        print("Somente a revisão do commit entrará nas worktrees.")
    for row in data["tasks"]:
        key = row["id"]
        if "status" not in row:
            for choice in row.get("routing", []):
                print(" ", key, choice["role"], end=" · ")
                policy.human_choice(choice)
            if "forecast" in row:
                print(" ", key, end=" · ")
                policy.human_forecast(row["forecast"])
            if row.get("tight_budget"):
                print(" ", key, "· soma das reservas acima do limite previsto")
            print(" ", key, "·", row["task"], "· escrita", ", ".join(row["scope"]) or "nenhuma")
            continue
        print(" ", key, "·", row["status"], "·", row.get("reason") or row.get("role") or "—")
        if "budget" in row and "execution" not in row:
            policy.human_balance(row["budget"])
            if "forecast" in row:
                policy.human_forecast(row["forecast"])
            for error in row.get("blocked_steps", {}).values():
                print(" ", error)
        if "routing" in row and "execution" not in row:
            policy.human_choice(row["routing"])
        if row["changed"]:
            print("    Alterações ·", ", ".join(row["changed"]))
        if "worktree" in row:
            print("    Worktree ·", row["worktree"])
            if "execution" in row:
                run_cli.human(row["execution"])
            if "usage" in row:
                usage.human(row["usage"])
    for entry in data["conflicts"]:
        print("Conflito ·", entry["kind"], "·", ", ".join(entry["tasks"]), "·", ", ".join(entry["paths"]))
    for key, result in data.get("results", {}).items():
        print("Rodada ·", key, "·", result["outcome"])
    print("Tarefas prontas ·", ", ".join(data["ready"]) or "nenhuma")
