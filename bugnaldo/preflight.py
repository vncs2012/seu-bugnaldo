"""Entrada local da fila. Somente o cliente pode acionar o coordenador."""

import io
import json
import os
from pathlib import Path

from . import orchestration, run_cli, workspace
from .revision import snapshot


def _current(args, reservation):
    """Antes da entrega, até o editor precisa estar na revisão que foi reservada."""
    from .cli import _load

    repo = args.repo.expanduser().resolve(strict=True)
    home = (args.codex_home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")).expanduser()
    state_path = run_cli.state_path(args, repo, home)
    with run_cli._transaction(state_path):
        state = workspace.read_json(state_path)
        orchestration.restore(_load(args, repo, home), state)
        packet = reservation["packet"]
        step = state["steps"].get(packet["id"])
        return bool(
            step
            and state["project"] == workspace.project_id(repo)
            and step.get("status") == "running"
            and step.get("ticket") == reservation["ticket"]
            and packet["revision"] == step["revision"]
            and state["snapshot"] == snapshot(repo, state["request"]["scope"])
        )


def _message(queue):
    # Origem fixa no pacote instalado. Nada do projeto é mesclado às instruções.
    guide = Path(__file__).with_name("skill") / "references" / "queue.md"
    return {"schema": 1, "guide": guide.read_text(encoding="utf-8").strip(), "queue": queue}


def _references(directory, queue, parsed, results):
    """Referências relativas ao lote privado. Não publique um arquivo trocado ou parcial."""
    from .worker_brief import project

    for item in queue["items"]:
        if item["action"] not in ("delegate", "resume"):
            continue
        i = item["index"]
        name = f"{i}.worker.json"
        packet = results[i]["reservation"]["packet"]
        saved = workspace.read_json(directory / name)
        if json.dumps(saved, sort_keys=True) != json.dumps(project(packet), sort_keys=True):
            raise ValueError("O resumo do agente diverge da reserva.")
        item["ref"] = name
        item["project"] = workspace.project_id(parsed[i].repo.expanduser())


def finish(directory, queue, parsed, results, *, first_message=False, worker_briefs=False):
    """A saída pública sinaliza prontidão. O conteúdo fica no diretório privado."""
    blocked = [item["index"] for item in queue["items"] if item["action"] == "stop"]
    summary = {
        "ready": False,
        "next": queue["next"],
        "failed": list(queue["failed"]),
        "blocked": blocked,
        "review": queue["review"],
        "verified": False,
    }
    if blocked or summary["failed"]:
        return {**summary, "next": "stop"}
    if not (queue["start"] or queue["direct"]):
        return summary
    for index in [*queue["start"], *queue["direct"], *queue["queue"]]:
        try:
            current = _current(parsed[index], results[index]["reservation"])
        except (OSError, ValueError, RuntimeError):
            current = False
        if not current:
            summary["failed"].append(index)
    if summary["failed"]:
        return {**summary, "next": "stop", "error": "Confira os estados e revisões antes de retomar."}
    # Publicar o arquivo por último evita que o consumidor veja uma fila parcial.
    try:
        if worker_briefs:
            _references(directory, queue, parsed, results)
        if first_message:
            workspace.write_json(directory / "message.json", _message(queue), compact=True)
            summary["message_file"] = "message.json"
        workspace.write_json(
            directory / "queue.json", {"schema": 1, "command": "coordinate", **queue}, compact=True
        )
    except (OSError, ValueError) as exc:
        raise ValueError(
            "Falha ao gravar a fila. Confira recibos e estados sem repetir as reservas."
        ) from exc
    return {**summary, "ready": True, "ready_file": "queue.json"}


def prepare_queue(
    operations,
    *,
    outbox,
    slots=1,
    allow_edit=False,
    allow_tests=False,
    inline_direct=False,
    worker_briefs=True,
    on_ready=None,
    on_message=None,
):
    """Prepare uma fila. on_ready recebe um caminho ou on_message recebe a mensagem JSON."""
    return _prepare(
        "operations", operations, outbox, slots, allow_edit, allow_tests, inline_direct, worker_briefs, on_ready, on_message
    )


def advance_queue(
    reports,
    *,
    outbox,
    slots=1,
    allow_edit=False,
    allow_tests=False,
    inline_direct=False,
    worker_briefs=True,
    on_ready=None,
    on_message=None,
):
    """Registre resultados com os recibos locais e reserve as próximas etapas permitidas."""
    return _prepare(
        "reports", reports, outbox, slots, allow_edit, allow_tests, inline_direct, worker_briefs, on_ready, on_message
    )


def _prepare(
    key, items, outbox, slots, allow_edit, allow_tests, inline_direct, worker_briefs, on_ready, on_message
):
    """Prepare uma rodada e, se pronta, notifique uma vez o cliente com o Path da fila.

    Somente o aplicativo escolhe a função de entrega. Se ela falhar, preserve
    a fila e os recibos. Não repita a operação.
    """
    from . import cli, coordinate

    if on_ready is not None and not callable(on_ready):
        raise ValueError("Informe uma função válida em on_ready.")
    if on_message is not None and (not callable(on_message) or on_ready is not None):
        raise ValueError("Escolha apenas uma função de entrega, on_ready ou on_message.")
    if type(slots) is not int or not 0 <= slots <= 3:
        raise ValueError("Informe de 0 a 3 vagas.")
    if any(type(v) is not bool for v in (allow_edit, allow_tests, inline_direct, worker_briefs)):
        raise ValueError("As permissões precisam ser booleanas.")
    target = Path(outbox).expanduser().absolute()
    argv = ["coordinate", "--json", "--prepare", "--outbox", str(target), "--slots", str(slots)]
    argv.append("--worker-briefs" if worker_briefs else "--no-worker-briefs")
    if key == "reports":
        argv.append("--reports")
    if on_message is not None:
        argv.append("--first-message")
    if allow_edit:
        argv.append("--allow-edit")
    if allow_tests:
        argv.append("--allow-tests")
    if inline_direct:
        argv.append("--inline-direct")
    parser = cli.parser()
    stream = io.BytesIO(json.dumps({key: items}, ensure_ascii=False).encode())
    result = coordinate.run(parser.parse_args(argv), parser, cli.run, stream=stream)
    if result["ready"] and on_ready is not None:
        on_ready(target / result["ready_file"])
    if result["ready"] and on_message is not None:
        payload = workspace.read_json(target / result["message_file"])
        on_message(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return result
