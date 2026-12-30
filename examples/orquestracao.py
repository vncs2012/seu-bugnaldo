"""Mostra as reservas e o retorno de um cliente de demonstração, sem IA ou rede."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="loja-") as temp:
        lab = Path(temp)
        repo = shutil.copytree(ROOT / "examples/store", lab / "loja")
        state, team, draft = (lab / f"{name}.json" for name in ("tarefa", "time", "entrevista"))
        env = {
            "HOME": temp,
            "CODEX_HOME": str(lab / "origem"),
            "PATH": os.defpath,
            "PYTHONUTF8": "1",
            "PYTHONNOUSERSITE": "1",
        }

        def call(*args):
            result = subprocess.run(
                [sys.executable, "-B", "-m", "bugnaldo", *map(str, args), "--repo", str(repo), "--json"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                timeout=20,
            )
            if result.returncode:
                raise RuntimeError(result.stdout.decode() or result.stderr.decode())
            return json.loads(result.stdout), len(result.stdout)

        def run(op, *args):
            return call("run", op, "--state", state, "--team", team, *args)[0]

        print("Loja de exemplo · respostas e agentes simulados · sem rede")
        init = ["init", "--draft", draft]
        first, _ = call(
            *init, "--set", "business=Loja que gerencia pedidos", "--set", "rules=Cada loja tem seu estoque"
        )
        print(first["next"]["context"], first["next"]["question"])
        init.append("--resume")
        compact, size = call(*init, "--compact")
        full, base = call(*init)
        if compact["next"] != full["next"]:
            raise RuntimeError("Pergunta divergente entre os formatos.")
        print(f"Mesmo turno · {base} bytes de JSON completo · {size} bytes no modo compacto")
        turn, _ = call(*init, "--set", "knowledge=docs/pedidos.md", "--set", "readers=desenvolvimento e QA")
        print("Recomendação ·", turn["next"]["recommendation"]["reason"])
        call(
            *init,
            "--set",
            "reuse=independente",
            "--set",
            "mode=equilibrado",
            "--set",
            "required=nenhum",
            "--out",
            team,
        )
        refinement, _ = call(
            "team",
            "refine",
            "--team",
            team,
            "--role",
            "qa",
            "--instruction",
            "Verifique cancelamentos",
            "--note",
            "docs/pedidos.md",
            "--dry-run",
            "--compact",
        )
        print("Prévia de ajuste do QA ·", refinement["changes"])

        source = repo / "estoque.py"
        source.write_text("def cancelar(saldo, quantidade, houve_baixa):\n    return saldo + quantidade\n")

        def check():
            # Executa apenas a função fixa criada acima na cópia descartável.
            code = "from estoque import cancelar; print(cancelar(4,3,True),cancelar(4,3,False))"
            return subprocess.check_output(
                [sys.executable, "-B", "-c", code], env=env, cwd=repo, timeout=10, text=True
            ).strip()

        before = check()
        run(
            "start",
            "--task",
            "Corrigir estoque.py ao cancelar uma venda",
            "--accept",
            "Devolver unidades apenas se houve baixa.",
            "--scope",
            "estoque.py",
        )
        dev = run("dispatch", "--brief", "--allow-edit")
        if dev["packet"]["role"] != "dev" or not dev["packet"]["context"]["sources"]:
            raise RuntimeError("Distribuição inesperada de contexto.")
        source.write_text(
            "def cancelar(saldo, quantidade, houve_baixa):\n    return saldo + quantidade if houve_baixa else saldo\n"
        )
        run(
            "report",
            "--ticket",
            dev["ticket"],
            "--instance",
            "demo-dev",
            "--outcome",
            "passed",
            "--summary",
            "Correção predefinida aplicada à cópia.",
            "--evidence",
            "Foi alterado apenas estoque.py.",
        )
        test = run("dispatch", "--brief")
        if test["packet"]["role"] != "tester" or test["packet"]["context"]["sources"]:
            raise RuntimeError("A nota foi compartilhada com o papel errado.")
        after = check()
        if (before, after) != ("7 7", "7 4"):
            raise RuntimeError("Falha na validação do cancelamento.")
        print(f"Saldo com e sem baixa · antes [{before}] · depois [{after}]")
        final = run(
            "report",
            "--ticket",
            test["ticket"],
            "--instance",
            "demo-test",
            "--outcome",
            "passed",
            "--summary",
            "Cenários de cancelamento conferidos.",
            "--evidence",
            f"Antes {before}. Depois {after}.",
        )
        if final["status"] != "reported" or any(s["revision"] != final["revision"] for s in final["steps"]):
            raise RuntimeError("Relatos de candidatos distintos.")
        print("Etapas da mesma revisão ·", " → ".join(r["role"] for r in final["steps"]))
        source.write_text(source.read_text() + "\n")
        if run("status")["status"] != "stale":
            raise RuntimeError("Evidência desatualizada aceita.")
        print("Alteração posterior detectada · relatos anteriores invalidados.")


if __name__ == "__main__":
    main()
