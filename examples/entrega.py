"""Entrega assistida em uma loja descartável, com pareceres e contadores simulados."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUITE = ["python3", "-B", "-m", "unittest", "discover"]
TEST = """import unittest
from entrega import frete

class Loja(unittest.TestCase):
    def test_frete(self):
        self.assertEqual(frete(80), 10)
        self.assertEqual(frete(120), 0)
"""
TASKS = [
    {
        "id": "envio",
        "task": "Ajustar oferta de frete",
        "scope": ["entrega.py"],
        "accept": [
            "Frete de 10 reais abaixo de 100 reais de compra e gratuito a partir de 100 reais, inclusive."
        ],
    },
    {
        "id": "prazo",
        "task": "Ajustar o prazo local",
        "scope": ["prazo.py"],
        "accept": ["O prazo local é de dois dias úteis."],
    },
]


class Shop:
    def __init__(self, lab):
        self.lab = lab
        self.repo = lab / "loja"
        self.team = lab / "time.json"
        self.root = lab / "lote"
        self.counts = lab / "exemplo.json"
        self.out = lab / "entrega.patch"
        self.env = {
            "HOME": str(lab),
            "CODEX_HOME": str(lab / "codex"),
            "PATH": os.defpath,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONNOUSERSITE": "1",
        }

    def git(self, *args, cwd=None):
        return subprocess.check_output(["git", *args], cwd=cwd or self.repo, env=self.env, timeout=15)

    def cli(self, *args, code=0):
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "bugnaldo", *map(str, args)],
            cwd=ROOT,
            capture_output=True,
            env=self.env,
            timeout=60,
        )
        result = json.loads(proc.stdout)
        if proc.returncode != code:
            raise RuntimeError(result.get("error") or "Resultado inesperado na demonstração.")
        return result

    def batch(self, operation, *args, code=0):
        return self.cli(
            "batch",
            operation,
            "--repo",
            self.repo,
            "--team",
            self.team,
            "--dir",
            self.root,
            "--json",
            *args,
            code=code,
        )

    def prepare(self):
        self.repo.mkdir()
        self.git("init", "-q", "--template=", "-b", "main")
        (self.repo / "entrega.py").write_text("def frete(total): return 0 if total >= 120 else 10\n")
        (self.repo / "prazo.py").write_text("dias_uteis = 4\n")
        (self.repo / "test_loja.py").write_text(TEST)
        self.git("add", ".")
        self.git("-c", "user.name=Loja", "-c", "user.email=test@example.invalid", "commit", "-qm", "Loja")
        (self.repo / "rascunho.txt").write_text("Em andamento\n")
        self.cli("init", "--repo", self.repo, "--out", self.team, "--json")
        manifest = self.lab / "manifesto.json"
        manifest.write_text(json.dumps({"tasks": TASKS}))
        self.counts.write_text(
            json.dumps({"input_tokens": 1000, "cached_input_tokens": 200, "output_tokens": 100})
        )
        self.batch("start", "--manifest", manifest)

    def attempt(self, task, value, number):
        for step in ("dev", "tester"):
            args = ["--allow-edit"] if step == "dev" else []
            claim = self.batch("dispatch", "--id", task, "--brief", *args)
            work = Path(claim["worktree"])
            if step == "dev":
                (work / claim["packet"]["scope"][0]).write_text(value)
                evidence = "Implementação predefinida da loja."
            else:
                subprocess.run(SUITE, cwd=work, env=self.env, check=True, capture_output=True, timeout=10)
                evidence = "Suíte individual passou."
            self.batch(
                "report",
                "--id",
                task,
                "--ticket",
                claim["ticket"],
                "--instance",
                f"{task}-{step}-{number}",
                "--outcome",
                "passed",
                "--summary",
                "Simulação",
                "--evidence",
                evidence,
                "--usage-file",
                self.counts,
            )

    def review(self):
        revision = self.batch("integrate")["revision"]
        self.batch("test", "--expect", revision, "--allow-exec", "--", *SUITE)
        return self.batch("ai-review", "--dispatch", "--expect", revision)

    def report(self, claim, instance, outcome, summary, evidence, *, simulated=True):
        args = ["--usage-file", self.counts] if simulated else []
        for item in evidence:
            args.extend(("--evidence", item))
        return self.batch(
            "ai-report",
            "--ticket",
            claim["ticket"],
            "--instance",
            instance,
            "--outcome",
            outcome,
            "--summary",
            summary,
            *args,
            code=0 if outcome == "passed" else 1,
        )

    def export(self):
        preview = self.batch("deliver", "--out", self.out)
        self.batch("deliver", "--out", self.out, "--approve", preview["proposal"])
        proof = self.batch("deliver", "--out", self.out, "--check")
        if preview["sha256"] != proof["sha256"]:
            raise RuntimeError("Patch divergente.")
        # O exemplo aplica o patch em um clone de prova, fora da loja usada pelo lote.
        copy = self.lab / "prova"
        self.git("clone", "-q", "--no-local", "--template=", self.repo, copy)
        self.git("apply", self.out, cwd=copy)
        subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "from entrega import frete; import prazo; assert frete(100) == 0 and prazo.dias_uteis == 2",
            ],
            cwd=copy,
            env=self.env,
            timeout=10,
            check=True,
        )
        if (
            self.git("status", "--porcelain").strip() != b"?? rascunho.txt"
            or (self.repo / "rascunho.txt").read_text() != "Em andamento\n"
        ):
            raise RuntimeError("A origem foi alterada.")


def main():
    with tempfile.TemporaryDirectory(prefix="bugnaldo-entrega-") as folder:
        shop = Shop(Path(folder))
        shop.prepare()
        shop.attempt("envio", "def frete(total): return 0 if total > 100 else 10\n", 1)
        shop.attempt("prazo", "dias_uteis = 2\n", 1)
        first = shop.review()
        print("A suíte passou com compras de R$ 80 e R$ 120.")
        shop.report(
            first,
            "leitor-1",
            "failed",
            "Falta o limite inclusivo.",
            ["envio [1] failed entrega.py:1 — Para R$ 100 o frete ainda custa R$ 10."],
        )
        shop.batch("deliver", "--out", shop.out, code=2)
        plan = shop.batch("rework")
        if plan["targets"] != ["envio"] or plan["preserved"] != ["prazo"]:
            raise RuntimeError("Seleção de retrabalho incorreta.")
        shop.batch("rework", "--apply", "--proposal", plan["proposal"])
        print("O parecer simulado bloqueou a entrega para R$ 100. Só o envio voltou ao time.")
        shop.attempt("envio", "def frete(total): return 0 if total >= 100 else 10\n", 2)
        second = shop.review()
        shop.report(
            second,
            "leitor-2",
            "passed",
            "Dois critérios conferidos.",
            [
                "envio [1] passed entrega.py:1 — Para R$ 100 o frete é gratuito e abaixo custa R$ 10.",
                "prazo [1] passed prazo.py:1 — O prazo é de dois dias úteis.",
            ],
        )
        shop.export()
        report = shop.batch("costs", "--rates", "2", "1", "10")
        for task in report["tasks"]:
            print(
                task["id"],
                "· tentativas",
                task["subtotal"]["attempts"],
                "· custo",
                task["subtotal"]["estimated_cost"],
            )
        print("Retrabalho dentro das tarefas ·", report["rework"]["estimated_cost"])
        print("Pareceres compartilhados ·", report["shared_reviews"]["subtotal"]["estimated_cost"])
        print(
            "Total ilustrativo ·",
            report["total"]["observed_tokens"],
            "tokens · custo",
            report["total"]["estimated_cost"],
        )
        print("Contadores e tarifas fictícios. Patch aplicado só no clone de prova. Origem preservada.")


if __name__ == "__main__":
    main()
