"""Verificação offline instalada junto com a CLI, sem depender do clone."""

import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory


def check(parser, run):
    checks = []

    def verify(condition, label):
        if not condition:
            raise ValueError(f"Falha na verificação local de {label}.")
        checks.append(label)

    with TemporaryDirectory(prefix="bugnaldo-check-") as directory:
        lab = Path(directory).resolve()
        repo = lab / "projeto"
        repo.mkdir()
        source = repo / "saldo.py"
        source.write_text("saldo = 1\n")
        team, state, catalog, counts = (
            lab / file for file in ("team.json", "run.json", "modelos.json", "uso.json")
        )
        catalog.write_text(
            json.dumps({"models": [{"id": "simulado", "tier": 3, "reserve": 150, "rates": ["2", "1", "10"]}]})
        )
        counts.write_text(json.dumps({"input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 10}))

        def cli(*args):
            return run(
                parser.parse_args(
                    [*map(str, args), "--repo", str(repo), "--codex-home", str(lab / "origem"), "--json"]
                )
            )

        draft = lab / "draft.json"
        result = cli(
            "init",
            "--models",
            catalog,
            "--draft",
            draft,
            "--set",
            "business=Loja",
            "--set",
            "rules=Conferir saldo",
            "--set",
            "knowledge=nenhuma",
            "--set",
            "reuse=independente",
            "--set",
            "mode=equilibrado",
            "--set",
            "required=nenhum",
            "--set",
            "preference=equilíbrio",
            "--set",
            "budget=400",
        )
        verify(result["next"] and result["next"]["key"] == "confirm_models", "entrevista")
        proposal = cli("init", "--draft", draft, "--resume", "--set", "confirm_models=sim", "--out", team)
        verify(proposal["saved_team"] and proposal["model_decision"] == "confirmed", "retomada")
        target = ("--dest", lab / "catalogo")
        files = cli("team", "preview", "--team", team, *target)["files"]
        verify(bool(files) and cli("team", "apply", "--team", team, *target)["files"] == files, "catálogo")
        task = ("--team", team, "--state", state)
        cli(
            "run",
            "start",
            *task,
            "--task",
            "Corrigir saldo",
            "--accept",
            "Saldo igual a dois",
            "--scope",
            "saldo.py",
        )
        for role in ("dev", "tester"):
            step = cli("run", "next", *task)
            verify(step["action"] == "dispatch" and step["ready"][0]["role"] == role, role)
            flags = ["--allow-edit"] if role == "dev" else []
            claim = cli("run", "dispatch", *task, "--brief", *flags)
            if role == "dev":
                source.write_text("saldo = 2\n")
            else:
                verify(source.read_text() == "saldo = 2\n", "alteração")
            cli(
                "run",
                "report",
                *task,
                "--ticket",
                claim["ticket"],
                "--instance",
                role,
                "--usage-file",
                counts,
                "--outcome",
                "passed",
                "--summary",
                "Simulação",
                "--evidence",
                "Saldo verificado",
            )
        verify(cli("run", "next", *task)["action"] == "review", "orquestração")
        cost = cli("usage", "--state", state)
        tokens = cost["totals"]["total_tokens"]
        verify(
            tokens == 220
            and cost["estimated_cost"] is not None
            and Decimal(cost["estimated_cost"]) == Decimal("0.00056"),
            "custos",
        )
        cli("team", "revert", *target)
        verify(not any(p.is_file() for p in (lab / "catalogo").rglob("*")), "reversão")
    return {"checks": checks, "simulated": True, "tokens": tokens, "estimated_cost": cost["estimated_cost"]}
