"""Entrevista, planejamento offline e execução explícita de etapas."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import batch_cli, brief, discovery, interview, knowledge, learning, memory, planning, policy, usage
from . import __version__, benchmark, coordination, efficiency, evidence, model_preview
from .team import compose, strings
from .workspace import clean, external, project_id, read_json, write_json


def parser():
    root = argparse.ArgumentParser(
        prog="bugnaldo", description="Da entrevista à execução de tarefas com o Codex."
    )
    root.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    actions = root.add_subparsers(dest="command", required=True)

    def command(sub, name, description):
        p = sub.add_parser(name, help=description, description=description)
        p.add_argument("--json", action="store_true", help="resposta JSON v1")
        if name == "usage":
            p.add_argument("--compact", action="store_true", help="resumo de custos em JSON")
        if name not in ("doctor", "self-test"):
            p.add_argument("--repo", type=Path, default=Path.cwd(), help="raiz do projeto")
        if name not in ("doctor", "inspect", "self-test", "evidence"):
            p.add_argument("--codex-home", type=Path, help="catálogo de origem para leitura")
        return p

    from . import coordinate

    coordinate.add_parser(actions)
    for name, label in (
        ("doctor", "Verificar instalação e recursos locais"),
        ("install", "Instalar a skill pública do Codex"),
        ("update", "Atualizar a skill usando a CLI instalada"),
        ("uninstall", "Remover a skill gerenciada"),
    ):
        cmd = actions.add_parser(name, help=label, description=label, allow_abbrev=False)
        cmd.add_argument("--json", action="store_true", help="resposta JSON v1")
        scope = cmd.add_mutually_exclusive_group()
        scope.add_argument("--project", action="store_true", help="projeto atual (padrão de instalação)")
        scope.add_argument("--global", dest="personal", action="store_true", help="todos os projetos do usuário")
        cmd.add_argument("--repo", type=Path, help="raiz do projeto em vez do diretório atual")
        cmd.add_argument("--codex", action="store_true", help="selecionar o Codex (padrão)")
        if name != "doctor":
            cmd.add_argument("--dry-run", action="store_true", help="mostrar alterações sem gravar")
    command(actions, "self-test", "Ensaiar entrevista, equipe, execução e custos em diretório temporário")
    command(actions, "inspect", "Examinar estrutura, tecnologias e testes sugeridos")
    disc = command(actions, "discover", "Listar metadados de agentes, skills, plugins e MCPs")
    disc.add_argument("--kind", choices=["agent", "skill", "mcp", "plugin"])
    disc.add_argument("--limit", type=int, default=12, help="máximo exibido, entre 1 e 150")
    disc.add_argument("--offset", type=int, default=0, help="pular registros da seleção")
    init = command(actions, "init", "Propor uma equipe, sem instalar perfis")
    init.add_argument(
        "--strategy",
        choices=["quick", "guided", "import", "manual"],
        help="rápida, entrevista, importar ou arquivo manual",
    )
    init.add_argument("--config", type=Path, help="arquivo JSON manual ou equipe para importar")
    team = actions.add_parser("team", help="Gerenciar perfis em um catálogo de laboratório")
    operations = team.add_subparsers(dest="operation", required=True)
    from . import refine

    models = command(operations, "models", "Rever os modelos de uma equipe sem refazer a entrevista")
    models.add_argument("--team", type=Path, required=True)
    for cmd in (init, models):
        cmd.add_argument(
            "--models",
            nargs="?",
            const=True,
            type=Path,
            metavar="ARQUIVO",
            help="perguntar modelos autorizados ou importar um catálogo JSON externo",
        )
        cmd.add_argument("--draft", type=Path, help="rascunho da entrevista fora do projeto")
        cmd.add_argument("--resume", action="store_true", help="retomar --draft")
        cmd.add_argument(
            "--set",
            dest="updates",
            action="append",
            default=[],
            metavar="CAMPO=VALOR",
            help="resposta de entrevista confirmada, repetível",
        )
        cmd.add_argument("--out", type=Path, help="salvar proposta em novo JSON fora do projeto")
    revise = refine.add_parser(operations)
    for cmd in (init, revise, models):
        cmd.add_argument(
            "--compact", action="store_true", help="JSON resumido para o próximo turno da conversa"
        )
    for name, description in [
        ("preview", "Conferir sem gravar"),
        ("apply", "Aplicar ou atualizar perfis"),
        ("revert", "Remover apenas artefatos gerenciados no destino"),
    ]:
        cmd = command(operations, name, description)
        cmd.add_argument("--dest", type=Path, required=True, help="pasta de laboratório isolada")
        if name != "revert":
            cmd.add_argument("--team", type=Path, required=True)
    for name, description in [
        ("plan", "Planejar uma tarefa sem executá-la"),
        ("context", "Consultar instruções de um papel do plano"),
    ]:
        cmd = command(actions, name, description)
        cmd.add_argument("--team", type=Path, required=True)
        cmd.add_argument("--task", required=True, help="objetivo")
        cmd.add_argument("--accept", action="append", required=True, help="critério de aceite, repetível")
        cmd.add_argument("--risk", choices=["auto", "low", "normal", "high"], default="auto")
        if name == "plan":
            planning.mode_option(cmd)
            cmd.add_argument("--adaptive-qa", action="store_true", help="prever QA funcional condicional")
            cmd.add_argument(
                "--lean", action="store_true", help="usar autoteste em alteração simples de baixo risco"
            )
            cmd.add_argument("--scope", action="append", default=[], help="arquivo relativo, repetível")
            cmd.add_argument("--compact", action="store_true", help="omitir as linhas da previsão em JSON")
            policy.options(cmd)
        if name == "context":
            brief.options(cmd)
            cmd.add_argument("--role", required=True, help="ID do papel selecionado")
            cmd.add_argument("--limit", type=int, default=4000, help="bytes do bloco JSON UTF-8")
    from . import run_cli

    run_cli.add_parser(actions, command)
    batch_cli.add_parser(actions, command)
    for module in (knowledge, memory, usage, learning, evidence, efficiency, benchmark, coordination):
        module.add_parser(actions, command)
    return root


def _proposal_paths(a, repo, home):
    for path in (a.out, a.draft):
        if path and external(path, repo).is_relative_to(home.resolve()):
            raise ValueError("Salve respostas e propostas fora do catálogo de origem.")
    out = external(a.out, repo) if a.out else None
    if out and out.exists():
        raise ValueError("A proposta já existe. Escolha outro arquivo de saída.")
    if out and a.draft and out == external(a.draft, repo):
        raise ValueError("Separe os caminhos da equipe e do rascunho.")
    return out


def _interview(a, repo, home, info, resources, existing=None):
    models = None
    if a.models is True:
        models = {}
    elif a.models:
        models = policy.catalog(read_json(usage.input_path(a.models, repo, home)))
    return interview.guided(
        repo,
        info,
        resources,
        draft=a.draft,
        resume=a.resume,
        updates=a.updates,
        interactive=not (a.json or a.updates),
        models=models,
        existing=existing,
    )


def _team_models(a, repo, home):
    out = _proposal_paths(a, repo, home)
    original = read_json(a.team)
    existing = _load(a, repo, home, data=original)
    info = {"stack": existing["stack"], "docs": []}
    status, proposal = _interview(a, repo, home, info, [], existing)
    result = {"strategy": "models", "installed": False, **status}
    if proposal is not None:
        saved = bool(out and status["model_decision"] != "declined")
        # Conservar até as justificativas dos vínculos originais após a revalidação.
        original.pop("model_policy", None)
        if "model_policy" in proposal:
            original["model_policy"] = proposal["model_policy"]
        if saved:
            write_json(out, original)
        result.update(team=proposal, saved_team=saved)
    return result


def _init(a, repo, home):
    guided = a.draft or a.resume or a.updates or a.models
    strategy = a.strategy or ("guided" if guided else "manual" if a.config else "quick")
    if guided and strategy != "guided":
        raise ValueError("--draft, --resume, --models e --set são opções da entrevista guided.")
    if a.config and strategy not in ("manual", "import"):
        raise ValueError("Use --config com manual ou import.")
    if strategy == "manual" and not a.config:
        raise ValueError("Forneça a configuração manual em --config.")
    out = _proposal_paths(a, repo, home)
    info = discovery.inspect_project(repo)
    resources = discovery.discover_agents(repo, home)
    result = {"strategy": strategy, "warnings": info["warnings"]}
    if strategy == "guided":
        status, config = _interview(a, repo, home, info, resources)
        result.update(status)
        if config is None:
            return result
    elif a.config:
        config = read_json(a.config)
    elif strategy == "import":
        config = {"reuse": "only"}
    else:
        config = {}
    team = compose(repo, config, resources, info["stack"])
    if out:
        write_json(out, team)
    result.update(team=team, saved_team=bool(out), installed=False)
    return result


def _load(a, repo, home, *, data=None):
    scoped = (
        a.command in ("search", "impact", "memory", "batch")
        or getattr(a, "memory", None)
        or getattr(a, "focus", None) is not None
    )
    if scoped and any(p.is_symlink() for p in a.team.expanduser().absolute().parents):
        raise ValueError("Use o caminho real da equipe, sem links.")
    if data is None:
        data = read_json(a.team)
    if not {"project", "roles", "schema"} <= data.keys():
        raise ValueError("Use uma equipe de init --out. Para arquivos manuais, use init --config.")
    resources = [] if a.command in ("search", "impact") else discovery.discover_agents(repo, home)
    stack = strings(data.get("stack", []))
    return compose(repo, data, resources, stack, defer_notes=bool(scoped))


def run(a):
    if a.command == "coordinate":
        from . import coordinate

        return coordinate.run(a, parser(), run)
    if a.command in ("install", "update", "uninstall", "doctor"):
        from .catalog import manage_skill

        if a.personal and a.repo:
            raise ValueError("Use --repo apenas para o projeto.")
        if a.command == "doctor":
            info = {"version": __version__, **discovery.doctor()}
            if not (a.project or a.personal or a.repo):
                return info
        base = Path.home() if a.personal else a.repo or Path.cwd()
        report = manage_skill(a.command, base, personal=a.personal, dry_run=getattr(a, "dry_run", False))
        if a.command == "doctor":
            return {**info, "installation": report}
        return report
    if a.command == "self-test":
        from .self_test import check

        return check(parser(), run)
    repo = a.repo.expanduser().resolve(strict=True)
    if not repo.is_dir():
        raise ValueError("Use a raiz de um projeto em --repo.")
    if a.command == "evidence":
        return evidence.run(a)
    if a.command == "inspect":
        return discovery.inspect_project(repo)
    home = (a.codex_home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")).expanduser()
    if a.command == "optimize":
        return efficiency.run(a, repo, home)
    if a.command == "benchmark":
        return benchmark.run(a, repo, home)
    if a.command == "batch":
        return batch_cli.run(a, repo, home, _load)
    if a.command == "learn":
        return learning.run(a, repo, home, _load(a, repo, home))
    if a.command == "usage":
        return usage.run(a, repo, home)
    if a.command in ("search", "impact"):
        return knowledge.run(a, repo, _load(a, repo, home))
    if a.command == "memory":
        return memory.run(a, repo, home, _load(a, repo, home))
    if a.command == "discover":
        if not 1 <= a.limit <= 150:
            raise ValueError("Use --limit entre 1 e 150.")
        return discovery.discover(repo, home, kind=a.kind, limit=a.limit, offset=a.offset)
    if a.command == "init":
        return _init(a, repo, home)
    if a.command in ("orchestrate", "advance"):
        if a.command == "advance":
            from . import tester

            tester.validate(a)
        if a.worker_brief and not (a.reserve and a.brief and a.compact and a.json):
            raise ValueError("Use --worker-brief com --reserve --brief --compact --json.")
        return coordination.run(a, repo, home, _load)
    if a.command == "run":
        from . import run_cli

        return run_cli.run(a, repo, home, _load)
    if a.command == "team":
        if a.operation == "models":
            return _team_models(a, repo, home)
        if a.operation == "refine":
            from . import refine

            return refine.run(a, repo, home, _load(a, repo, home))
        if os.name != "posix":
            raise ValueError("O instalador de laboratório requer um sistema POSIX.")
        from . import catalog

        dest = external(a.dest, repo)
        if (
            repo.is_relative_to(dest)
            or home.resolve().is_relative_to(dest)
            or dest.is_relative_to(home.resolve())
        ):
            raise ValueError("Isole o destino do projeto e do catálogo de origem.")
        if a.operation == "revert":
            return catalog.revert(dest, project_id(repo))
        fn = catalog.preview if a.operation == "preview" else catalog.apply
        return fn(dest, _load(a, repo, home))
    team = _load(a, repo, home)
    plan_options = {}
    if a.command == "plan" and (a.lean or a.mode):
        from .revision import validate_scope

        plan_options = {"mode": a.mode, "lean": a.lean, "scope": validate_scope(repo, a.scope)}
    plan = planning.plan(team, clean(a.task, 2000), strings(a.accept), a.risk, **plan_options)
    if a.command == "context":
        if not 1 <= a.limit <= 65536:
            raise ValueError("O limite deve estar entre 1 e 65536 bytes.")
        store = usage.input_path(a.memory, repo, home) if a.memory else None
        return {"block": brief.context(team, plan, a.role, repo, a.limit, focus=a.focus, store=store)}
    config = policy.load(a, repo, home, team)
    if a.adaptive_qa:
        from .functional import configure

        configure(
            team,
            {
                "adaptive_qa": True,
                "mode": a.mode,
                "policy": config,
                "accept": strings(a.accept),
                "scope": plan_options.get("scope", []),
            },
            plan,
        )
    return {**plan, **policy.preview(config, plan)}


def _access(value):
    return "edição no escopo" if value == "scoped-edit" else "só leitura"


def _installation(data):
    print("Skill do Codex ·", data["status"], "·", data["destination"])
    for item in data["files"]:
        if item["action"] != "unchanged":
            print(item["action"], item["path"])
    if not data["dry_run"] and data["status"] in ("installed", "updated", "current"):
        print("No Codex, use $seu-bugnaldo. Mantenha bugnaldo no PATH.")


def human(cmd, data):
    if cmd in ("install", "update", "uninstall"):
        return _installation(data)
    if "adaptive" in data:
        print("Modo da tarefa ·", data["adaptive"]["effective"], data["adaptive"]["reason"])
    if "decision" in data:
        print("Orientação ·", json.dumps(data["decision"], ensure_ascii=False))
    if cmd in ("orchestrate", "advance"):
        return coordination.human(data)
    if cmd in ("benchmark", "optimize", "evidence"):
        return {"benchmark": benchmark, "optimize": efficiency, "evidence": evidence}[cmd].human(data)
    for message in data.get("warnings", []):
        print("Aviso ·", message)
    if cmd == "learn":
        return learning.human(data)
    if cmd == "batch":
        return batch_cli.human(data)
    if cmd == "usage":
        return usage.human(data)
    if cmd in ("search", "impact"):
        return knowledge.human(data)
    if cmd == "memory":
        return memory.human(data)
    if cmd == "self-test":
        print("Verificação local concluída ·", ", ".join(data["checks"]))
        print("Uso simulado ·", data["tokens"], "tokens · custo estimado", data["estimated_cost"])
        return
    if cmd == "doctor":
        if "installation" in data:
            _installation(data["installation"])
        print("Bugnaldo", data["version"])
        print("Python", data["python"])
        for tool, found in data["tools"].items():
            print(f"{tool:<15}", "encontrado" if found else "ausente")
        for issue in data["issues"]:
            print("Aviso ·", issue)
    elif cmd == "inspect":
        print(data["name"], "·", data["git"]["kind"] or "sem marcador Git")
        for field, label in (
            ("stack", "Tecnologias"),
            ("tests", "Testes sugeridos"),
            ("docs", "Documentos"),
            ("ci", "CI"),
            ("instructions", "Instruções"),
        ):
            print(label, "·", ", ".join(data[field][:10]) or "nenhum")
    elif cmd == "discover":
        print("Inventário local · sessão não verificada")
        print(" · ".join(f"{k} {v}" for k, v in data["counts"].items()) or "Nenhum recurso identificado.")
        for item in data["resources"]:
            state = "desativado" if item["enabled"] is False else "encontrado"
            print(f"  {item['kind']:<8} {item['name']} · {item['source']} · {state}")
        if data["omitted"]:
            print(f"Restam {data['omitted']} itens. Continue com --offset {data['next_offset']}.")
    elif cmd == "init" or data.get("strategy") == "models":
        if "team" not in data:
            interview.show_question(data)
            print("Próxima pergunta ·", data["next"]["question"])
            print("Rascunho salvo." if data["saved_draft"] else "Nenhuma resposta gravada.")
            return
        if "model_preview" in data:
            model_preview.human(data["model_preview"])
        if data.get("model_decision") == "declined":
            print("Política de modelos recusada.")
            if data["strategy"] == "models":
                print("Equipe original mantida. Nenhuma nova equipe gravada.")
                return
        if data.get("model_decision") == "client":
            print("Seleção de modelos pelo cliente.")
        t = data["team"]
        print(f"Proposta {t['project']} · {t['mode']} · entrega local")
        print("Objetivo ·", t["business"])
        for note in t["knowledge"]:
            print(f"Nota · {note['path']} → {', '.join(note['roles'])}")
        for role in t["roles"]:
            print(
                f"  {role['id']:<12} {role['agent'] or 'pendente'} · {_access(role['code_access'])} · {role['reason']}"
            )
        print("Equipe salva." if data["saved_team"] else "Prévia. Use --out para salvar a equipe.")
        print("Nenhum agente instalado ou executado.")
    elif cmd == "run":
        from . import run_cli

        return run_cli.human(data)
    elif cmd == "team":
        if "changes" in data:
            from . import refine

            return refine.human(data)
        for item in data["files"]:
            print(f"{item['action']:<10} {item['path']}")
    elif cmd == "plan":
        print(f"Plano offline · risco {data['risk']} · sem execução")
        if "lean" in data:
            print("Plano enxuto ·", data["lean"]["reason"])
        for key in data["roles"]:
            print(
                f"  {key} · {data['agents'][key]['name'] or 'sem perfil'} · {_access(data['code_access'][key])} · {data['reasons'][key]}"
            )
        for choice in data.get("routing", []):
            print(" ", choice["role"], end=" · ")
            policy.human_choice(choice)
        if "forecast" in data:
            policy.human_forecast(data["forecast"])
        if data.get("tight_budget"):
            print("A soma das reservas previstas supera o limite da tarefa.")
        print("Fora do plano ·", ", ".join(data["excluded"]) or "nenhum")
        for item in data["pending"]:
            print("Pendente ·", item)
    else:
        print(json.dumps(data["block"], ensure_ascii=False, separators=(",", ":")))


def _compact(data):
    """Mantém avisos e pendências. Envia o time só nas decisões de composição."""
    if "reservation" in data and "next" in data:
        return coordination.compact(data)
    if "shared_reviews" in data:
        from . import costs

        return costs.compact(data)
    if "steps" in data or "tasks" in data:
        return policy.compact_plan(data)
    if "changes" in data:
        return {key: value for key, value in data.items() if key != "team"}
    result = {
        key: data[key]
        for key in (
            "strategy",
            "next",
            "confirmed",
            "saved_draft",
            "model_decision",
            "saved_team",
            "warnings",
            "gaps",
            "installed",
        )
        if key in data
    }
    if "model_preview" in data:
        result["model_preview"] = model_preview.compact(data["model_preview"])
    question = (result.get("next") or {}).get("key")
    if question == "business":
        result["observed"] = data["observed"]
        # Uma única inspeção para o diagnóstico e a composição provisória.
        result["preview"] = {
            "provisional": True,
            "roles": [
                {key: role[key] for key in ("id", "agent", "origin", "source", "available")}
                for role in data["preview"]["roles"]
            ],
        }
    if question in ("rules", "knowledge", "mode"):
        result["inferred"] = data["inferred"]
    if question in ("reuse", "bindings"):
        result["preview"] = data["preview"]
    if "team" in data:
        team = data["team"]
        result["team"] = {key: team[key] for key in ("mode", "required", "knowledge", "reuse")}
        result["team"]["roles"] = [
            {key: role[key] for key in ("id", "agent", "origin", "code_access")} for role in team["roles"]
        ]
    return result


def main(argv=None):
    a = parser().parse_args(argv)
    try:
        if getattr(a, "compact", False) and not a.json:
            raise ValueError("Use --compact com --json.")
        if a.command == "usage" and a.compact and (a.details or a.count_stdin):
            raise ValueError("Use --compact com --state e sem --details.")
        data = run(a)
        evidence_failed = a.command == "evidence" and evidence.failed(data)
        if a.json:
            # A equipe persistida é local. Não reenviar os vínculos na conversa.
            if isinstance(data.get("team"), dict) and "vocabulary" in data["team"]:
                data = dict(data, team={k: v for k, v in data["team"].items() if k != "vocabulary"})
            if getattr(a, "compact", False):
                data = {"usage": usage.compact, "evidence": evidence.compact}.get(a.command, _compact)(data)
            if getattr(a, "worker_brief", False) and data.get("reservation"):
                from .worker_brief import project

                reservation = data["reservation"]
                packet = reservation["packet"]
                reservation["packet"] = {"id": packet["id"], "agent": packet["agent"], **project(packet)}
            print(
                json.dumps(
                    {"schema": 1, "command": a.command, **data}, ensure_ascii=False, separators=(",", ":")
                )
            )
        else:
            human(a.command, data)
        if evidence_failed or data.get("reservation_error") or data.get("chain_error"):
            return 1
        if a.command in ("batch", "coordinate") and data.get("failed"):
            return 1
        if a.command == "run" and a.operation == "codex" and data.get("outcome") != "passed":
            return 1
        return 0
    except (ValueError, OSError) as error:
        message = (
            str(error)
            if isinstance(error, ValueError) and not isinstance(error, UnicodeError)
            else ("Não foi possível acessar o arquivo ou diretório. Confira formato, caminhos e permissões.")
        )
        if a.json:
            print(json.dumps({"schema": 1, "command": a.command, "error": message}, ensure_ascii=False))
        else:
            print("Erro ·", message, file=sys.stderr)
        return 2
