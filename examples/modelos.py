"""Roteamento, orçamento e histórico. Modelos, contadores e tarifas fictícios."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="bugnaldo-modelos-") as directory:
        lab = Path(directory)
        repo = lab / "loja"
        repo.mkdir()
        (repo / "saldo.py").write_text("saldo = 1\n")
        team = lab / "equipe.json"
        history = lab / "historico.json"
        policy = lab / "modelos.json"
        shutil.copyfile(ROOT / "examples/modelos.json", policy)
        counts = lab / "medicao.json"
        counts.write_text(
            json.dumps({"input_tokens": 1000, "cached_input_tokens": 200, "output_tokens": 100})
        )
        env = {
            "PATH": os.defpath,
            "HOME": directory,
            "CODEX_HOME": str(lab / "codex"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONNOUSERSITE": "1",
        }

        def cli(*args, code=0):
            process = subprocess.run(
                [sys.executable, "-B", "-m", "bugnaldo", *map(str, args), "--repo", repo, "--json"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                timeout=20,
            )
            data = json.loads(process.stdout)
            if process.returncode != code:
                raise RuntimeError(data.get("error") or "Falha no ensaio.")
            return data

        cli("init", "--out", team)
        job = [
            "--team",
            team,
            "--task",
            "Corrigir saldo da loja",
            "--accept",
            "Saldo igual a 2",
            "--policy",
            policy,
        ]
        for risk in ("low", "normal", "high"):
            plan = cli("plan", *job, "--risk", risk)
            print("Risco", risk, "· primeira etapa ·", plan["routing"][0]["model"])

        def run(op, *args, code=0):
            return cli("run", op, "--state", state, "--team", team, *args, code=code)

        def report(claim, name, outcome):
            return run(
                "report",
                "--ticket",
                claim["ticket"],
                "--instance",
                name,
                "--outcome",
                outcome,
                "--summary",
                "Simulação",
                "--evidence",
                "Cenário sintético",
                "--usage-file",
                counts,
                "--model",
                claim["routing"]["model"],
            )

        # O mesmo perfil em oito execuções distintas, sem criar oito agentes reais.
        for i in range(8):
            state = lab / f"tentativa-{i}.json"
            cli("run", "start", "--state", state, "--scope", "saldo.py", *job, "--token-budget", 2000)
            first = run("dispatch", "--brief", "--allow-edit")
            report(first, "autor", "failed")
            cli("learn", "--state", state, "--team", team, "--out", history, "--apply")

        plan = cli("plan", *job, "--history", history)
        choice = plan["routing"][0]
        if choice["model"] != "exemplo-forte" or choice["reason"] != "history_avoid":
            raise RuntimeError("O histórico deveria alterar a sugestão para o perfil de implementação.")
        print("Com oito falhas comparáveis ·", choice["model"], "· motivo", choice["reason"])

        # A última tarefa guarda a política original. O novo histórico afeta planos futuros.
        run("retry", "--step", "s1")
        before = run("budget")["budget"]
        if before["remaining"] != 900 or run("status")["ready"]:
            raise RuntimeError("A nova tentativa deveria aguardar saldo.")
        run("dispatch", "--brief", "--allow-edit", code=2)
        print("Saldo de", before["remaining"], "tokens · nova reserva bloqueada sem chamar o modelo.")
        run("budget", "--set", 4000)
        second = run("dispatch", "--brief", "--allow-edit")
        (repo / "saldo.py").write_text("saldo = 2\n")
        report(second, "outro-autor", "passed")
        tester = run("dispatch", "--brief")
        report(tester, "teste", "passed")
        print(
            "Após o ajuste autorizado · correção",
            second["routing"]["model"],
            "· teste",
            tester["routing"]["model"],
        )
        usage = cli("usage", "--state", state, "--details")
        if Decimal(usage["estimated_cost"]) != Decimal("0.0112") or usage["totals"]["total_tokens"] != 3300:
            raise RuntimeError("Consumo inesperado.")
        print(
            "Última tarefa ·",
            usage["totals"]["total_tokens"],
            "tokens · custo estimado",
            usage["estimated_cost"],
        )
        for item in usage["by_model"]:
            print(" ", item["model"], "· tentativas", item["attempts"], "· custo", item["estimated_cost"])
        learned = cli("learn", "--state", state, "--team", team, "--out", history, "--apply")
        if learned["sources"] != 8:
            raise RuntimeError("O reprocessamento duplicou uma fonte.")
        print("Oito fontes após a retomada. Todos os dados são simulados, sem provedor ou instalação.")


if __name__ == "__main__":
    main()
