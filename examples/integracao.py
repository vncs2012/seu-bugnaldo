"""Regressão que só aparece ao combinar frete e cupom. Sem modelo, rede ou publicação."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITE = ["python3", "-B", "-m", "unittest", "discover"]
TEST = """import unittest
from frete import custo
from cupom import desconto

class Checkout(unittest.TestCase):
    def test_total(self):
        self.assertGreaterEqual(custo() - desconto(custo()), 0)
"""


def main():
    with tempfile.TemporaryDirectory(prefix="bugnaldo-loja-") as tmp:
        lab = Path(tmp)
        repo, team, manifest, root = (lab / name for name in ("loja", "time.json", "tarefas.json", "lote"))
        repo.mkdir()
        env = {
            "PATH": os.defpath,
            "HOME": tmp,
            "CODEX_HOME": str(lab / "codex"),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONNOUSERSITE": "1",
        }

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=repo, env=env, timeout=10)

        def cli(*args, code=0):
            result = subprocess.run(
                [sys.executable, "-B", "-m", "bugnaldo", *map(str, args)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                timeout=60,
            )
            data = json.loads(result.stdout)
            if result.returncode != code:
                raise RuntimeError(data.get("error") or data.get("comparison") or "Falha na demonstração.")
            return data

        def batch(op, *args, code=0):
            return cli("batch", op, "--repo", repo, "--team", team, "--dir", root, "--json", *args, code=code)

        def report(claim, name, evidence):
            return batch(
                "report",
                "--id",
                claim["id"],
                "--ticket",
                claim["ticket"],
                "--instance",
                name,
                "--outcome",
                "passed",
                "--summary",
                "Ensaio local",
                "--evidence",
                evidence,
            )

        def attempt(key, text, number):
            claim = batch("dispatch", "--id", key, "--brief", "--allow-edit")
            tree = Path(claim["worktree"])
            if tree != root / "trees" / key or claim["packet"]["scope"] != [key + ".py"]:
                raise RuntimeError("Reserva inesperada.")
            (tree / (key + ".py")).write_text(text)
            report(claim, f"dev-{key}-{number}", f"Alteração predefinida em {key}.py")
            test = batch("dispatch", "--id", key, "--brief")
            subprocess.run(SUITE, cwd=tree, env=env, timeout=10, check=True, capture_output=True)
            report(test, f"teste-{key}-{number}", "Teste de total não negativo passou na tarefa isolada.")
            print("Teste individual passou ·", key, "· tentativa", number)

        git("init", "-q", "--template=", "-b", "main")
        (repo / "frete.py").write_text("def custo(): return 10\n")
        (repo / "cupom.py").write_text("def desconto(valor): return 0\n")
        (repo / "test_checkout.py").write_text(TEST)
        git("add", ".")
        git(
            "-c", "user.name=Loja", "-c", "user.email=test@example.invalid", "commit", "-qm", "Loja sintética"
        )
        original = git("worktree", "list", "--porcelain")
        (repo / "cupom.py").write_text("# rascunho local\n")
        cli("init", "--repo", repo, "--out", team, "--json")
        tasks = [
            {
                "id": "frete",
                "task": "Corrigir frete local",
                "scope": ["frete.py"],
                "accept": ["Frete custa 5 reais"],
            },
            {
                "id": "cupom",
                "task": "Implementar cupom de frete",
                "scope": ["cupom.py"],
                "accept": ["Descontar até 8 reais, limitado ao valor do frete"],
            },
        ]
        manifest.write_text(json.dumps({"tasks": tasks}))
        batch("start", "--manifest", manifest)
        attempt("frete", "def custo(): return 5\n", 1)
        attempt("cupom", "def desconto(valor): return 8\n", 1)
        review = batch("review")
        first = batch("integrate", "--expect", review["revision"])
        print("Revisão estática ·", len(review["review"]["files"]), "arquivos · sem bloqueios")
        result = batch("test", "--allow-exec", "--diagnose", "--", *SUITE, code=1)["comparison"]
        if result["classification"] != "regression":
            raise RuntimeError(result)
        print("Regressão combinada · frete de R$ 5 menos cupom de R$ 8 resulta em R$ -3.")
        for probe in result["probes"]:
            print("Teste sem a mudança de", probe["without"], "·", probe["status"])
        preview = batch("rework")
        if preview["targets"] != ["cupom", "frete"]:
            raise RuntimeError("A interação entre as tarefas não foi identificada.")
        print("As duas mudanças interagem. O critério do cupom define onde corrigir.")
        selected = batch(
            "rework",
            "--apply",
            "--id",
            "cupom",
            "--expect",
            preview["revision"],
            "--reason",
            "Respeitar o limite do valor do frete no cálculo do desconto.",
        )
        if selected["preserved"] != ["frete"]:
            raise RuntimeError("A tarefa independente perdeu a validação.")
        attempt("cupom", "def desconto(valor): return min(8, valor)\n", 2)
        last = batch("integrate")
        checked = batch("test", "--allow-exec", "--expect", last["revision"], "--", *SUITE)
        if (
            not checked["tests_passed"]
            or checked["verified"]
            or first["revision"] == last["revision"]
            or (repo / "cupom.py").read_text() != "# rascunho local\n"
            or git("worktree", "list", "--porcelain") != original
        ):
            raise RuntimeError("Revisão ou preservação da origem inesperada.")
        print("Nova candidata · base e combinação passaram · frete preservado · total R$ 0.")
        print("Agentes simulados, testes reais. Origem intacta. Nenhum merge ou publicação.")


if __name__ == "__main__":
    main()
