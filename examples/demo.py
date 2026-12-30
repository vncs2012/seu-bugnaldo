"""Ensaio offline da interface pública em um ambiente descartável."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory(prefix="loja-") as tmp:
        lab = Path(tmp)
        repo = shutil.copytree(ROOT / "examples/store", lab / "loja")
        origin = lab / "origem"
        (origin / "agents").mkdir(parents=True)
        (origin / "agents/backend.toml").write_text(
            'name = "backend"\ndescription = "Desenvolvimento Python."\n'
            'developer_instructions = "Trabalhe apenas na API de pedidos."\n',
            encoding="utf-8",
        )
        env = {
            "HOME": tmp,
            "CODEX_HOME": str(origin),
            "PATH": os.defpath,
            "PYTHONUTF8": "1",
            "PYTHONNOUSERSITE": "1",
        }
        elapsed = []
        command = [sys.executable, "-B", "-m", "bugnaldo"]

        def cli(*args):
            start = time.perf_counter()
            process = subprocess.run(
                [*command, *args, "--repo", repo, "--json"],
                env=env,
                capture_output=True,
                cwd=ROOT,
                encoding="utf-8",
                timeout=30,
            )
            elapsed.append(time.perf_counter() - start)
            if process.returncode:
                raise RuntimeError(process.stdout or process.stderr)
            return json.loads(process.stdout)

        state, team, dest = lab / "draft.json", lab / "time.json", lab / "sandbox"
        print("Loja fictícia · " + ", ".join(cli("inspect")["stack"]))
        print("Recursos locais", cli("discover")["counts"])
        draft = cli(
            "init",
            "--draft",
            state,
            "--set",
            "business=Lojas com estoque individual",
            "--set",
            "rules=Isolar os dados de cada loja",
        )
        print("Entrevista interrompida ·", draft["next"]["question"])
        proposal = cli(
            "init",
            "--draft",
            state,
            "--resume",
            "--set",
            "knowledge=docs/pedidos.md",
            "--set",
            "readers=dev,qa",
            "--set",
            "reuse=complete",
            "--set",
            "mode=balanced",
            "--set",
            "required=-",
            "--out",
            team,
        )
        for role in proposal["team"]["roles"]:
            print(f"  {role['id']} · {role['agent']} · {role['origin']}")
        options = ["--team", team, "--dest", dest]
        preview = cli("team", "preview", *options)
        if dest.exists():
            raise RuntimeError("A prévia alterou o destino.")
        applied = cli("team", "apply", *options)
        repeated = cli("team", "apply", *options)
        if preview["files"] != applied["files"] or any(f["action"] != "unchanged" for f in repeated["files"]):
            raise RuntimeError("A aplicação não corresponde à prévia ou alterou arquivos sem necessidade.")
        print("Catálogo temporário · prévia, aplicação e reaplicação conferidas")
        simple = cli(
            "plan",
            "--team",
            team,
            "--task",
            "Corrigir o título do README",
            "--accept",
            "O título identifica a loja.",
        )
        high = [
            "--team",
            team,
            "--task",
            "Corrigir permissão de consulta de pedidos",
            "--accept",
            "Um usuário só vê pedidos da própria loja.",
        ]
        critical = cli("plan", *high)
        print("Plano de documentação ·", ", ".join(simple["roles"]))
        print("Plano de permissões ·", ", ".join(critical["roles"]))
        for role in critical["roles"]:
            block = cli("context", *high, "--role", role)["block"]
            if bool(block["sources"]) != (role in {"dev", "qa"}):
                raise RuntimeError("Falha de isolamento do conhecimento.")
            size = len(json.dumps(block, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            print(f"  {role} · {size} bytes de contexto · {block['reads']} leitura(s) de nota")
        cli("team", "revert", "--dest", dest)
        if any(p.is_file() for p in dest.rglob("*")):
            raise RuntimeError("A reversão deixou arquivos gerenciados.")
        print(f"Reversão conferida · {len(elapsed)} chamadas de CLI em {sum(elapsed):.2f} s")
        print("Nenhum agente executado. Disponibilidade na sessão e tokens reais não medidos.")


if __name__ == "__main__":
    main()
