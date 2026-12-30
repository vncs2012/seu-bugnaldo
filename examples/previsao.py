"""Da medição ao orçamento por tarefa. Oito fontes sintéticas, nenhuma chamada de IA."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="bugnaldo-previsao-") as directory:
        lab = Path(directory)
        repo = lab / "loja"
        repo.mkdir()
        (repo / "saldo.py").write_text("saldo = 1\n")
        team, history, counts = (lab / name for name in ("equipe.json", "historico.json", "uso.json"))
        env = {
            "PATH": os.defpath,
            "HOME": directory,
            "CODEX_HOME": str(lab / "codex"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "PYTHONNOUSERSITE": "1",
        }

        def cli(*args):
            response = subprocess.run(
                [sys.executable, "-B", "-m", "bugnaldo", *map(str, args), "--repo", repo, "--json"],
                env=env,
                cwd=ROOT,
                capture_output=True,
                timeout=20,
            )
            result = json.loads(response.stdout)
            if response.returncode:
                raise RuntimeError(result["error"])
            return result

        cli(
            "init",
            "--set",
            "business=Loja fictícia",
            "--set",
            "rules=Conferir saldo",
            "--set",
            "knowledge=nenhuma",
            "--set",
            "mode=equilibrado",
            "--set",
            "reuse=independente",
            "--set",
            "required=nenhum",
            "--set",
            "models=medio:2:150,forte:3:300",
            "--set",
            "preference=equilíbrio",
            "--set",
            "budget=sem limite",
            "--set",
            "confirm_models=sim",
            "--out",
            team,
        )
        task = ("--task", "Corrigir saldo", "--accept", "Saldo positivo")
        options = ("--history", history)

        def run(op, *flags):
            return cli("run", op, "--team", team, "--state", state, *flags)

        def attempt(instance, total, outcome="passed"):
            claim = run("dispatch", "--brief", "--allow-edit")
            counts.write_text(
                json.dumps({"input_tokens": total - 10, "cached_input_tokens": 20, "output_tokens": 10})
            )
            return run(
                "report",
                "--instance",
                instance,
                "--ticket",
                claim["ticket"],
                "--outcome",
                outcome,
                "--summary",
                "Simulação",
                "--evidence",
                "Cenário sintético",
                "--usage-file",
                counts,
            )

        # Em duas execuções a implementação falha. Uma instância mais forte corrige.
        for n, tokens in enumerate([100, 110, 120, 130, 140, 150, 200, 250], start=1):
            state = lab / f"anterior-{n}.json"
            run("start", *task, "--scope", "saldo.py")
            attempt("autor", tokens, "failed" if n <= 2 else "passed")
            if n <= 2:
                run("retry", "--step", "s1")
                attempt("correcao", 290)
            attempt("testes", 90)
            learned = cli("learn", "--state", state, "--team", team, "--out", history, "--apply")
            if learned["sources"] != n:
                raise RuntimeError("Quantidade inesperada de fontes.")
            if n == 7:
                early = cli("plan", "--team", team, *task, *options)["forecast"]
                print("Sete fontes · reservas do catálogo ·", early["suggested_budget"], "tokens")
                assert early["historical_steps"] == 0

        plan = cli("plan", "--team", team, *task, *options, "--token-budget", 350)
        prediction = plan["forecast"]
        print("Oito fontes · previsão por etapa")
        for step in prediction["steps"]:
            print(
                f"  {step['role']} · média {step['expected_tokens']} · P80 {step['p80']} · margem de repetição {step['retry_tokens']} · sugestão {step['suggested_budget']}"
            )
        print(
            f"Consumo esperado {prediction['expected_tokens']} · orçamento sugerido {prediction['suggested_budget']}"
        )
        assert not plan["tight_budget"] and prediction["exceeds_limit"]
        print("As reservas de 300 cabem em 350. A sugestão de 400 ultrapassa esse limite em 50.")
        state = lab / "nova.json"
        initial = run("start", *task, "--scope", "saldo.py", *options, "--auto-budget")
        assert initial["budget"]["limit"] == 400
        print("Nova tarefa sem teto prévio · limite automático", initial["budget"]["limit"])
        partial = attempt("autor", 160)
        print(
            "Depois do desenvolvimento · total projetado", partial["forecast"]["progress"]["projected_tokens"]
        )
        attempt("testes", 100)
        measured = cli("usage", "--state", state)["forecast"]
        assert measured["delta_tokens"] == 20 and measured["budget_delta"] == -140
        print(
            f"Uso simulado {measured['actual_tokens']} · diferença da previsão {measured['delta_tokens']:+d} · diferença da sugestão {measured['budget_delta']:+d}"
        )
        print("Histórico criado com learn em diretório temporário. Nenhum modelo executado.")


if __name__ == "__main__":
    main()
