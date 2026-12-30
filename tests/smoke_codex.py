"""Ensaio manual do executável real com um provedor simulado em loopback."""

import contextlib
import io
import json
import os
import subprocess
import tempfile
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from bugnaldo import codex_exec
from bugnaldo.cli import main
from bugnaldo.revision import digest, team_identity


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        if self.path != "/v1/responses" or not 0 < length < 2_000_000 or "Authorization" in self.headers:
            self.send_error(400)
            return
        raw = self.rfile.read(length)
        if b"measured_sources" in raw or b"suggested_budget" in raw:
            self.send_error(400)
            return
        model = json.loads(raw)["model"]
        self.server.models.append(model)
        reviewing = getattr(self.server, "reviewing", False)
        if reviewing:
            self.server.marker_seen = b"BUGNALDO_AGENTS_MARKER" in raw
            self.server.packet_seen = b"independent-review" in raw
        if gate := getattr(self.server, "gate", None):
            # As duas requisições precisam estar em curso antes de liberar uma resposta.
            gate.wait()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        msg = json.dumps(
            {"outcome": "passed", "summary": "Prova de transporte", "evidence": ["Resposta simulada"]}
        )
        if reviewing:
            msg = json.dumps(
                {
                    "outcome": "passed",
                    "summary": "Leitura sintética de dois arquivos.",
                    "evidence": [
                        f"{key} [1] passed {key}.py:1 — saldo positivo." for key in ("loja", "oficina")
                    ],
                }
            )
        item = {
            "type": "message",
            "id": "msg_01",
            "status": "completed",
            "role": "assistant",
            "content": [{"type": "output_text", "text": msg, "annotations": []}],
        }
        resp = {
            "id": "resp_01",
            "object": "response",
            "model": model,
            "output": [],
            "created_at": 1,
            "status": "in_progress",
        }
        counters = {
            "input_tokens": 1234,
            "input_tokens_details": {"cached_tokens": 234},
            "output_tokens": 80,
            "output_tokens_details": {"reasoning_tokens": 16},
            "total_tokens": 1314,
        }
        for event in (
            {"type": "response.created", "response": resp},
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": dict(item, content=[], status="in_progress"),
            },
            {
                "type": "response.output_text.delta",
                "output_index": 0,
                "item_id": "msg_01",
                "content_index": 0,
                "delta": msg,
            },
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {
                "type": "response.completed",
                "response": dict(resp, status="completed", output=[item], usage=counters),
            },
        ):
            self.wfile.write(("event: " + event["type"] + "\ndata: " + json.dumps(event) + "\n\n").encode())
            self.wfile.flush()


def smoke():
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        server.models = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        repo, home, team, state = (Path(tmp) / name for name in ("repo", "home", "team.json", "run.json"))
        repo.mkdir()
        (home / ".codex").mkdir(parents=True)
        original = codex_exec._run
        modes = []

        def local_only(args, repo, env, prompt, timeout):
            modes.append(args[args.index("--sandbox") + 1])
            args[-1:-1] = [
                "-c",
                'model_provider="lab"',
                "-c",
                'model_providers.lab={name="Simulado",wire_api="responses",base_url="http://127.0.0.1:%d/v1",request_max_retries=0,stream_max_retries=0}'
                % server.server_port,
                *([] if "--model" in args else ["--model", "teste"]),
            ]
            usage = original(args, repo, env, prompt, timeout)
            if repo.name in ("loja", "oficina") and args[args.index("--sandbox") + 1] == "workspace-write":
                (repo / f"{repo.name}.py").write_text("saldo = 2\n")
            return usage

        def cli(*args):
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                params = list(map(str, args))
                pos = params.index("--") if "--" in params else len(params)
                params[pos:pos] = ["--repo", str(repo), "--json"]
                code = main(params)
            result = json.loads(buffer.getvalue())
            if code:
                raise RuntimeError(result.get("error") or str(result))
            return result

        def step(op, *args):
            return cli("run", op, "--team", team, "--state", state, *args)

        env = {"PATH": os.environ["PATH"], "HOME": str(home), "CODEX_HOME": str(home / ".codex")}
        try:
            with patch.dict(os.environ, env, clear=True), patch.object(codex_exec, "_run", local_only):
                cli("init", "--out", team)
                step(
                    "start",
                    "--task",
                    "Corrigir título no README",
                    "--accept",
                    "Título presente",
                    "--scope",
                    "README.md",
                )
                for flags in (["--allow-edit"], []):
                    result = step("codex", "--allow-exec", "--timeout", 15, *flags)
                    if result["result"]["evidence"] != ["Resposta simulada"]:
                        raise RuntimeError("O cliente não devolveu a resposta esperada.")
                if modes != ["workspace-write", "read-only"] or result["status"] != "reported":
                    raise RuntimeError("Sequência de execução inesperada.")
                report = cli("usage", "--state", state, "--details")
                totals = report["totals"]
                print("Consumo sintético recebido pelo Codex CLI", totals)
                if report["coverage"] != "complete" or any(
                    totals.get(key) != n
                    for key, n in (
                        ("input_tokens", 2468),
                        ("output_tokens", 160),
                        ("total_tokens", 2628),
                        ("cached_input_tokens", 468),
                    )
                ):
                    raise RuntimeError("Contagem inesperada no transporte de eventos Codex.")
                print("Codex CLI · edição e leitura · transporte conferido com provedor simulado.")

                def git(*args):
                    subprocess.run(["git", "-C", repo, *args], check=True, timeout=10)

                git("init", "--template=", "-q", "-b", "main")
                (repo / "AGENTS.md").write_text("BUGNALDO_AGENTS_MARKER\n")
                (repo / "test_shop.py").write_text(
                    "import unittest\nclass Shop(unittest.TestCase):\n"
                    "    def test_shop(self): self.assertGreater(1, 0)\n"
                )
                git("add", "AGENTS.md", "test_shop.py")
                git(
                    "-c",
                    "user.name=Laboratório",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "--allow-empty",
                    "-qm",
                    "Base sintética",
                )
                manifest = home / "tasks.json"
                tasks = [
                    {
                        "id": name,
                        "scope": [name + ".py"],
                        "task": "Corrigir saldo",
                        "accept": ["Saldo positivo"],
                    }
                    for name in ("loja", "oficina")
                ]
                manifest.write_text(json.dumps({"tasks": tasks}))
                configured = home / "equipe-modelos.json"
                options = ["--team", configured, "--dir", home / "lote"]
                policy = home / "models.json"
                policy.write_text(
                    json.dumps(
                        {
                            "token_budget": 3000,
                            "models": [
                                {
                                    "id": "lab-" + role,
                                    "tier": 3,
                                    "roles": [role],
                                    "reserve": 1400,
                                    "rates": [str(price), "1", "10"],
                                }
                                for role, price in (("dev", 2), ("tester", 3), ("reviewer", 4))
                            ]
                            + [{"id": "lab-alternativo", "tier": 2, "reserve": 500}],
                        }
                    )
                )
                cli(
                    "team",
                    "models",
                    "--team",
                    team,
                    "--models",
                    policy,
                    "--set",
                    "preference=qualidade",
                    "--set",
                    "budget=sem limite",
                    "--set",
                    "confirm_models=sim",
                    "--out",
                    configured,
                )
                # Oito fontes sintéticas de um histórico v1 aprovado para a equipe.
                profile = json.loads(configured.read_text())
                agents = {row["id"]: row["agent"] for row in profile["roles"]}
                rows = [
                    dict(
                        agent=agents[role],
                        role=role,
                        model="lab-" + role,
                        risk="normal",
                        passed=1,
                        failed=0,
                        reworked=0,
                        measured=1,
                        tokens=tokens,
                    )
                    for role, tokens in (("dev", 1500), ("tester", 1250))
                ]
                data = {
                    "type": "bugnaldo-learning-v1",
                    "project": profile["project"],
                    "team": team_identity(profile),
                    "sources": {f"{n:032x}": rows for n in range(8)},
                }
                history = home / "history.json"
                history.write_text(json.dumps(dict(data, digest=digest(data))))
                initial = cli(
                    "batch", "start", "--manifest", manifest, "--history", history, "--auto-budget", *options
                )
                if any(
                    row["budget"]["limit"] != 2900 or row["forecast"]["historical_steps"] != 2
                    for row in initial["tasks"]
                ):
                    raise RuntimeError("Previsão de orçamento divergente.")
                server.gate = threading.Barrier(2, timeout=15)
                wave = cli("batch", "codex", *options, "--allow-exec", "--allow-edit", "--timeout", 25)
                if wave["ready"] != ["loja", "oficina"] or wave["failed"]:
                    raise RuntimeError("Rodada de edição inesperada.")
                wave = cli("batch", "codex", *options, "--allow-exec", "--timeout", 25)
                if wave["status"] != "reported" or wave["verified"]:
                    raise RuntimeError("Falha na rodada de validação.")
                rows = cli("batch", "status", *options, "--details")["tasks"]
                if any(item["usage"]["totals"]["total_tokens"] != 2628 for item in rows):
                    raise RuntimeError("Os contadores das tarefas não estão isolados.")
                print("Codex CLI · duas chamadas simultâneas por rodada · quatro respostas sintéticas.")
                server.gate = None
                server.reviewing = True
                cli("batch", "integrate", *options)
                cli("batch", "test", *options, "--allow-exec", "--", "python3", "-B", "-m", "unittest")
                marker = home / ".codex/AGENTS.md"
                marker.write_text("BUGNALDO_AGENTS_MARKER")
                try:
                    cli("batch", "ai-review", *options, "--allow-exec", "--timeout", 25)
                except RuntimeError as error:
                    if "--dispatch" not in str(error) or hasattr(server, "marker_seen"):
                        raise
                else:
                    raise RuntimeError("O revisor iniciou com instruções globais.")
                marker.unlink()
                result = cli("batch", "ai-review", *options, "--allow-exec", "--timeout", 25)
                if not server.packet_seen or server.marker_seen or modes[-1] != "read-only":
                    raise RuntimeError("Instruções externas ou acesso incorreto no parecer do Codex.")
                if server.models != [
                    "teste",
                    "teste",
                    "lab-dev",
                    "lab-dev",
                    "lab-tester",
                    "lab-tester",
                    "lab-reviewer",
                ]:
                    raise RuntimeError("O provedor local recebeu modelos diferentes dos selecionados.")
                costs = cli("batch", "costs", *options)
                if any(item["forecast"]["delta_tokens"] != -122 for item in costs["tasks"]):
                    raise RuntimeError("O consumo medido não confere com a comparação da previsão.")
                print("Por tarefa · previsão 2.750 · limite automático 2.900 · uso sintético 2.628.")
                print("Custo simulado ·", costs["total"]["estimated_cost"])
                if Decimal(costs["total"]["estimated_cost"]) != Decimal("0.01917"):
                    raise RuntimeError("Tarifas por modelo não conferem com os contadores sintéticos.")
                print("Modelos recebidos pelo provedor local ·", server.models[2:])
                if result["status"] != "passed" or costs["total"]["observed_tokens"] != 6570:
                    raise RuntimeError("Parecer ou contagem da revisão inesperados.")
                path = home / "lojas.patch"
                preview = cli("batch", "deliver", *options, "--out", path)
                cli("batch", "deliver", *options, "--out", path, "--approve", preview["proposal"])
                cli("batch", "deliver", *options, "--out", path, "--check")
                print(
                    "Revisão independente em leitura · sem marcador do AGENTS · 6.570 tokens sintéticos com revisão · patch conferido."
                )

        finally:
            server.shutdown()


if __name__ == "__main__":
    smoke()
