"""Duas mudanças simultâneas em uma loja temporária, sem IA nem rede."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTA = """Frete local custa sete reais por encomenda.

A vitrine destaca os produtos da estação e os organiza pela data de entrada na loja.
O catálogo de inverno entra no ar em junho. O estoque das lojas físicas aparece em
uma seção separada, organizada por bairro e cidade.

Cada recibo exibe o nome da loja e o número da venda.

A retirada no balcão ocorre durante o horário comercial. A loja envia uma mensagem
quando a compra fica disponível. Clientes podem consultar a fila no painel da entrada.

Os relatórios de atendimento agrupam as conversas por loja e por período.
Os indicadores semanais incluem o tempo de resposta, a quantidade de atendimentos
e as dúvidas mais frequentes.
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", action="store_true", help="usar o contador opcional já preparado")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bugnaldo-lote-") as tmp:
        lab = Path(tmp)
        repo, team, manifest, root = (lab / p for p in ("loja", "equipe.json", "lote.json", "rodada"))
        repo.mkdir()
        env = {
            "PATH": os.defpath,
            "HOME": tmp,
            "CODEX_HOME": str(lab / "codex"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "PYTHONNOUSERSITE": "1",
            "PYTHONUTF8": "1",
        }
        if args.count and "TIKTOKEN_CACHE_DIR" in os.environ:
            env["TIKTOKEN_CACHE_DIR"] = os.environ["TIKTOKEN_CACHE_DIR"]

        def git(*params):
            return subprocess.check_output(["git", *params], cwd=repo, env=env, timeout=10)

        def cli(*params, stdin=None):
            proc = subprocess.run(
                [sys.executable, "-B", "-m", "bugnaldo", *map(str, params), "--repo", repo, "--json"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                input=stdin,
                timeout=30,
            )
            if proc.returncode:
                raise RuntimeError((proc.stdout or proc.stderr).decode())
            return json.loads(proc.stdout)

        def batch(op, *params):
            options = [] if op == "plan" else ["--dir", root]
            return cli("batch", op, "--team", team, *options, *params)

        git("init", "-q", "--template=", "-b", "main")
        (repo / "loja.md").write_text(NOTA, encoding="utf-8")
        fixes = {"frete": "def frete(): return 7\n", "recibo": "def recibo(): return 'Loja 42'\n"}
        for name in fixes:
            (repo / f"{name}.py").write_text(f"def {name}(): return None\n")
        git("add", ".")
        git("-c", "user.name=Loja", "-c", "user.email=test@example.invalid", "commit", "-qm", "Base local")
        original = git("worktree", "list", "--porcelain")
        (repo / "frete.py").write_text("# Rascunho do usuário\n")
        cli(
            "init",
            "--out",
            team,
            "--set",
            "business=Loja de artesanato",
            "--set",
            "rules=Validar o pedido",
            "--set",
            "knowledge=loja.md",
            "--set",
            "readers=dev",
            "--set",
            "reuse=independent",
            "--set",
            "mode=balanced",
            "--set",
            "required=-",
        )
        tasks = [
            {
                "id": "frete",
                "task": "Corrigir frete",
                "accept": ["Frete local igual a sete"],
                "scope": ["frete.py"],
            },
            {
                "id": "recibo",
                "task": "Corrigir recibo",
                "accept": ["Exibir identificação e número no recibo"],
                "scope": ["recibo.py"],
            },
        ]
        manifest.write_text(json.dumps({"tasks": [tasks[0], dict(tasks[1], scope=["frete.py"])]}))
        conflict = batch("plan", "--manifest", manifest)["conflicts"][0]
        print("Conflito detectado antes de criar as worktrees ·", conflict["kind"], *conflict["paths"])
        manifest.write_text(json.dumps({"tasks": tasks}))
        start = batch("start", "--manifest", manifest, "--parallel", 2)
        print("Tarefas liberadas ·", *start["ready"])
        claims = {key: batch("dispatch", "--id", key, "--brief", "--allow-edit") for key in start["ready"]}
        for task in tasks:
            key = task["id"]
            claim = claims[key]
            raw = cli(
                "context",
                "--team",
                team,
                "--role",
                "dev",
                "--task",
                task["task"],
                "--accept",
                task["accept"][0],
            )["block"]
            selected = claim["packet"]["context"]
            full, small = [
                json.dumps(block, ensure_ascii=False, separators=(",", ":")).encode()
                for block in (raw, selected)
            ]
            if (
                claim["optimization"]["full_bytes"] != len(full)
                or len(small) >= len(full)
                or not any(key in note["text"].lower() for note in selected["sources"])
            ):
                raise RuntimeError("O contexto perdeu informação ou a medição divergiu.")
            print(f"{key} · contexto automático · {len(full)} → {len(small)} bytes")
            if args.count:
                counts = [cli("usage", "--count-stdin", stdin=text)["text_tokens"] for text in (full, small)]
                print(f"{key} · {counts[0]} → {counts[1]} tokens de texto (o200k_base)")

        gate = threading.Barrier(2, timeout=10)

        def worker(name):
            claim = claims[name]
            tree = Path(claim["worktree"])
            if tree != root / "trees" / name or claim["packet"]["scope"] != [name + ".py"]:
                raise RuntimeError("O diretório ou escopo diverge da reserva.")
            gate.wait()
            (tree / (name + ".py")).write_text(fixes[name])
            return name

        with ThreadPoolExecutor(2) as pool:
            completed = list(pool.map(worker, claims))

        def report(key, ticket, role, proof):
            return batch(
                "report",
                "--id",
                key,
                "--ticket",
                ticket,
                "--instance",
                role + "-" + key,
                "--outcome",
                "passed",
                "--summary",
                "Ensaio local",
                "--evidence",
                proof,
            )

        for key in completed:
            report(key, claims[key]["ticket"], "dev", "Alteração predefinida em " + key + ".py")
        tests = {
            "frete": "from frete import frete; assert frete()==7",
            "recibo": "from recibo import recibo; assert recibo()=='Loja 42'",
        }
        for key, test in tests.items():
            claim = batch("dispatch", "--id", key, "--brief")
            subprocess.run(
                [sys.executable, "-IB", "-c", "import sys; sys.path.insert(0,'.'); " + test],
                cwd=claim["worktree"],
                env=env,
                check=True,
                timeout=10,
            )
            report(key, claim["ticket"], "tester", test)
        result = batch("status")
        if (
            result["status"] != "reported"
            or result["verified"]
            or result["conflicts"]
            or git("worktree", "list", "--porcelain") != original
            or (repo / "frete.py").read_text() != "# Rascunho do usuário\n"
        ):
            raise RuntimeError("Confira as alterações e os relatos do laboratório.")
        print(
            "Duas edições simultâneas e dois testes locais concluídos. Rascunho e Git da origem preservados."
        )
        print("Agentes simulados · sem provedor, integração de código ou publicação.")


if __name__ == "__main__":
    main()
