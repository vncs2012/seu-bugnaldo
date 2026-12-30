"""Loja descartável. Nenhuma chamada de IA, credencial ou configuração real."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description="Busca, impacto e memória em uma loja fictícia.")
    parser.add_argument(
        "--count", action="store_true", help="medir o JSON dos blocos com o tiktoken já preparado"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="loja-") as tmp:
        lab = Path(tmp)
        repo = shutil.copytree(ROOT / "examples/store", lab / "loja")
        team, state, proposal, store = [
            lab / f"{name}.json" for name in ("equipe", "tarefa", "proposta", "memoria")
        ]
        env = {
            "HOME": tmp,
            "CODEX_HOME": str(lab / "codex"),
            "PATH": os.defpath,
            "PYTHONNOUSERSITE": "1",
            "PYTHONUTF8": "1",
        }
        if args.count and os.environ.get("TIKTOKEN_CACHE_DIR"):
            env["TIKTOKEN_CACHE_DIR"] = os.environ["TIKTOKEN_CACHE_DIR"]

        def cli(*params, stdin=None):
            process = subprocess.run(
                [sys.executable, "-B", "-m", "bugnaldo", *map(str, params), "--repo", repo, "--json"],
                input=stdin,
                env=env,
                capture_output=True,
                cwd=ROOT,
                timeout=20,
            )
            if process.returncode:
                raise RuntimeError((process.stdout or process.stderr).decode())
            return json.loads(process.stdout)

        def run(op, *params):
            return cli("run", op, "--team", team, "--state", state, *params)

        note = repo / "docs/pedidos.md"
        extra = """## Envio e retirada

Pedidos retirados no balcão ficam disponíveis por cinco dias úteis. A pessoa apresenta o código de retirada e um documento. Quando a retirada é feita por terceiro, o nome precisa estar registrado antes da chegada à loja.

## Recebimento de mercadorias

A equipe confere a identificação do fornecedor e registra o lote antes de organizar a vitrine. Produtos com avaria seguem para inspeção. A etiqueta de preço só pode ser impressa depois da conferência de quantidade e validade.

## Relatórios

O fechamento diário lista vendas por canal e as agrupa pela loja que recebeu cada pedido. As exportações usam o horário local da filial, incluem a data de emissão e preservam as casas decimais dos valores.

## Atendimento

Trocas de tamanho devem informar a variação de origem e a desejada. Se a nova variação estiver indisponível no balcão, ofereça transferência de outra loja e registre o prazo previsto.
"""
        note.write_text(note.read_text() + "\n" + extra)
        code = repo / "estoque.py"
        code.write_text("def cancelar(saldo, quantidade, baixado):\n    return saldo + quantidade\n")
        (repo / "api.py").write_text(
            "from estoque import cancelar\n\ndef aplicar(*args):\n    return cancelar(*args)\n"
        )
        print("Loja fictícia · delegação simulada · sem provedor de IA")
        cli(
            "init",
            "--out",
            team,
            "--set",
            "business=Loja de artesanato",
            "--set",
            "rules=Respeitar o saldo",
            "--set",
            "knowledge=docs/pedidos.md",
            "--set",
            "readers=desenvolvimento e QA",
            "--set",
            "reuse=independente",
            "--set",
            "mode=equilibrado",
            "--set",
            "required=nenhum",
        )
        task = [
            "--task",
            "Corrigir o cancelamento de pedidos",
            "--accept",
            "Devolver unidades só após a baixa.",
        ]
        common = ["--team", team, "--role", "dev"]
        focus = ["--focus", "cancelamento baixa"]
        hit = cli("search", *common, "--query", focus[-1])["sources"][0]
        print(f"Regra encontrada · {hit['path']} · linhas {hit['start_line']} a {hit['end_line']}")
        print(hit["text"])
        if cli("search", "--team", team, "--role", "tester", "--query", focus[-1])["reads"]:
            raise RuntimeError("A nota foi lida por um papel não autorizado.")
        impact = cli("impact", *common, "--symbol", "cancelar", "--file", "estoque.py", "--file", "api.py")
        for group in ("definitions", "relationships", "references"):
            for item in impact[group]:
                print(f"{item['kind']} · {item['path']}:{item['line']}")

        for label, options in (("integral", []), ("por trechos", focus)):
            block = cli("context", *common, *task, *options)["block"]
            raw = json.dumps(block, ensure_ascii=False, separators=(",", ":")).encode()
            if block["truncated"] or not any("baixa já ocorreu" in src["text"] for src in block["sources"]):
                raise RuntimeError("O contexto perdeu a regra esperada.")
            print(f"Contexto {label} · {len(raw)} bytes", end="")
            if args.count:
                count = cli("usage", "--count-stdin", stdin=raw)
                print(f" · {count['text_tokens']} tokens ({count['encoding']})", end="")
            print()

        run("start", *task, "--scope", "estoque.py")
        dev = run("dispatch", "--brief", "--allow-edit", *focus)
        code.write_text(
            "def cancelar(saldo, quantidade, baixado):\n    return saldo + quantidade if baixado else saldo\n"
        )
        run(
            "report",
            "--ticket",
            dev["ticket"],
            "--instance",
            "dev-exemplo",
            "--outcome",
            "passed",
            "--summary",
            "Ajuste predefinido na cópia.",
            "--evidence",
            "Condição de baixa adicionada ao retorno.",
        )
        pending = run("resume")
        if pending["retained"] != ["s1"] or pending["ready"] != ["s2"]:
            raise RuntimeError("A execução não preservou a etapa válida.")
        print("Retomada · implementação preservada · etapa de testes liberada.")
        test = run("dispatch", "--brief", "--step", pending["ready"][0])
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "from estoque import cancelar; assert cancelar(4,3,True)==7 and cancelar(4,3,False)==4",
            ],
            cwd=repo,
            env=env,
            check=True,
            timeout=10,
        )
        run(
            "report",
            "--ticket",
            test["ticket"],
            "--instance",
            "teste-exemplo",
            "--outcome",
            "passed",
            "--summary",
            "Conferência em leitura.",
            "--evidence",
            "Com baixa retornou 7, sem baixa retornou 4.",
        )
        text = "No cancelamento, conferir também quando não houve baixa."
        cli(
            "memory",
            "propose",
            "--team",
            team,
            "--state",
            state,
            "--step",
            "s1",
            "--text",
            text,
            "--out",
            proposal,
        )
        cli("memory", "approve", "--team", team, "--proposal", proposal, "--store", store)
        new = ["context", *common, *task, *focus, "--memory", store]
        block = cli(*new)["block"]
        if len(block["memory"]) != 1:
            raise RuntimeError("A consulta não encontrou a memória aprovada.")
        print("Memória aprovada do dev ·", block["memory"][0]["text"])
        code.write_text(code.read_text() + "\n# Regra revisada.\n")
        block = cli(*new)["block"]
        if block["memory"] or block["memory_stale"] != 1:
            raise RuntimeError("A memória não foi invalidada.")
        print("Após a mudança na fonte · uma memória desatualizada ficou de fora.")
        budget = cli("usage", "--state", state)
        if budget["coverage"] != "unavailable":
            raise RuntimeError("Medição atribuída a uma simulação.")
        print("Consumo do provedor · indisponível. Os relatos foram simulados.")


if __name__ == "__main__":
    main()
