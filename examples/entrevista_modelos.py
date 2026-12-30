"""Entrevista de modelos por turnos. Sem provedor, catálogo ativo ou perfil instalado."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="entrevista-") as directory:
        lab = Path(directory)
        repo = lab / "loja"
        repo.mkdir()
        draft, team, other = (lab / name for name in ("rascunho.json", "equipe.json", "outra.json"))
        catalog = lab / "modelos.json"
        shutil.copyfile(ROOT / "examples/modelos.json", catalog)

        def cli(*args):
            result = subprocess.run(
                [sys.executable, "-B", "-m", "bugnaldo", *map(str, args), "--repo", repo, "--json"],
                env={
                    "HOME": directory,
                    "CODEX_HOME": str(lab / "codex"),
                    "PATH": os.defpath,
                    "PYTHONNOUSERSITE": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_CONFIG_NOSYSTEM": "1",
                },
                cwd=ROOT,
                capture_output=True,
                timeout=15,
                check=True,
            )
            return json.loads(result.stdout)

        def answer(*pairs, out=None):
            updates = [item for pair in pairs for item in ("--set", pair)]
            save = ["--out", out] if out else []
            return cli("init", "--draft", draft, "--resume", "--compact", *updates, *save)

        first = cli(
            "init",
            "--draft",
            draft,
            "--models",
            catalog,
            "--compact",
            "--set",
            "business=Loja de artesanato",
            "--set",
            "rules=Não duplicar pagamentos",
            "--set",
            "knowledge=nenhuma",
            "--set",
            "reuse=independente",
            "--set",
            "mode=equilibrado",
            "--set",
            "required=nenhum",
        )
        question = first["next"]
        print("Bugnaldo ·", question["question"], question["recommendation"]["reason"])
        print("Correção de exemplo de risco normal, antes de limitar o orçamento")
        for option in question["options"]:
            if estimate := question["comparison"].get(option["value"]):
                print(
                    f"  {option['label']} · {estimate['reserve']} tokens · referência {estimate['reference_cost']}"
                )
        print("Pessoa · Prefiro economizar nas correções comuns e manter a revisão de pagamentos.")
        budget = answer("preference=economia")["next"]
        print("Bugnaldo ·", budget["question"], budget["context"])
        proposal = answer("budget=catálogo", out=team)
        assert not team.exists()
        print("Bugnaldo ·", *proposal["model_preview"]["warnings"])
        print("Pessoa · Ajusta o limite para 8.000 tokens.")
        corrected = answer("budget=8000")
        assert corrected["next"]["key"] == "confirm_models"
        route = corrected["model_preview"]["choices"][0]
        print(
            "Bugnaldo · Desenvolvimento por risco ·",
            route["low"][0],
            "→",
            route["normal"][0],
            "→",
            route["high"][0],
        )
        print("Bugnaldo ·", corrected["next"]["question"])
        print("Pessoa · Sim.")
        saved = answer("confirm_models=sim", out=team)
        assert saved["saved_team"] and not saved["installed"]
        original = team.read_bytes()

        def plan(target, task):
            # A proposta já inclui a política. Não é necessário passar --policy.
            return cli("plan", "--team", target, "--task", task, "--accept", "Valor correto")

        common = plan(team, "Corrigir saldo")
        critical = plan(team, "Corrigir pagamento")
        assert {choice["model"] for choice in critical["routing"]} == {"exemplo-forte"}
        assert critical["planned_reservations"] == 7500
        print(
            "Pagamento ·",
            len(critical["routing"]),
            "etapas ·",
            critical["planned_reservations"],
            "tokens em reservas",
        )
        cli(
            "team",
            "models",
            "--team",
            team,
            "--set",
            "preference=qualidade",
            "--set",
            "budget=catálogo",
            "--set",
            "confirm_models=sim",
            "--out",
            other,
        )
        alternate = plan(other, "Corrigir saldo")
        assert common["roles"] == alternate["roles"] and original == team.read_bytes()
        assert common["routing"][0]["model"] != alternate["routing"][0]["model"]
        print(
            "Mesma correção de saldo · economia",
            common["routing"][0]["model"],
            "· qualidade",
            alternate["routing"][0]["model"],
        )
        print("A primeira equipe permaneceu intacta. Nomes e preços fictícios. Nenhum modelo executado.")


if __name__ == "__main__":
    main()
