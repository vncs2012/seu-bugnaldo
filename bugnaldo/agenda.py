"""Fila curta do coordenador. O recibo completo nunca é encaminhado ao agente."""

import json
import os
from pathlib import Path

from . import dispatch_hint
from .workspace import external, write_json


def prepare(directory, operations):
    """Reserve uma saída privada e nova antes de alterar qualquer estado."""
    for args in operations:
        root = args.repo.expanduser().resolve(strict=True)
        target = external(directory, root)
        home = args.codex_home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        if (
            target.is_relative_to(home.expanduser().resolve())
            or set(target.parts) & {".git", ".agents", ".codex", ".aws", ".ssh"}
            or any((p / ".seu-bugnaldo-publico.json").exists() for p in target.parents)
        ):
            raise ValueError("Use uma saída fora dos catálogos e do projeto.")
        for path in (args.state, args.team, home):
            source = path.expanduser().resolve()
            if source.is_relative_to(target) or target.is_relative_to(source):
                raise ValueError("Separe a saída dos estados, equipes e catálogos.")
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    return target


def save(directory, index, result, *, selective=False):
    """Grave primeiro o recibo para recuperar uma reserva mesmo se o pacote falhar."""
    receipt = dict(result)
    filename = f"{index}.packet.json"
    if result.get("reservation"):
        receipt["reservation"] = dict(result["reservation"])
        packet = receipt["reservation"].pop("packet")
        receipt["reservation"]["packet_file"] = filename
    direct = selective and result.get("decision", {}).get("action") == "direct"
    if direct:
        receipt["reservation"]["direct_file"] = f"{index}.direct.json"
    write_json(directory / f"{index}.json", receipt)
    if result.get("reservation"):
        write_json(directory / filename, packet)
        if direct:
            write_json(directory / f"{index}.direct.json", direct_view(packet))


def _item(index, result):
    if "error" in result or "reservation_error" in result:
        return {"index": index, "action": "stop"}
    # Também aceita as reservas clássicas, que não trazem decision.
    decision = result.get("decision") or dispatch_hint.hint(result, "balanced")
    action = decision["action"]
    item = {"index": index, "action": action}
    if action in ("delegate", "direct"):
        reservation = result["reservation"]
        packet = reservation["packet"]
        item["role"] = packet["role"]
        item["code_access"] = packet["code_access"]
        if reservation.get("resume_instance"):
            item["action"] = "resume"
        signal = packet["context"].get("review", {}).get("signal")
        if signal:
            item["check"] = signal["action"]
    return item


# Teto da coleção JSON, incluindo chaves, separadores e chaves de índice.
DIRECT_BYTES = 8192


def _direct_packets(results, direct):
    """Inclua somente pacotes diretos inteiros. O arquivo privado é o fallback."""
    packets = {}
    size = 2
    for index in direct:
        view = direct_view(results[index]["reservation"]["packet"])
        entry = {str(index): view}
        encoded = json.dumps(entry, ensure_ascii=False, separators=(",", ":")).encode()
        increment = len(encoded) - 2 + int(bool(packets))
        if size + increment <= DIRECT_BYTES:
            packets.update(entry)
            size += increment
    return packets


def build(results, slots, failed, *, prioritize_work=False, selective=False, inline_direct=False):
    """Preencha as vagas antes do trabalho direto. Nunca aguarde uma fila já encerrada."""
    items = [
        {"index": i, "action": "stop"} if i in failed else _item(i, result)
        for i, result in enumerate(results)
    ]
    workers = [i["index"] for i in items if i["action"] in ("delegate", "resume")]
    direct = [i["index"] for i in items if i["action"] == "direct"]
    if prioritize_work:
        workers = prioritize(results, workers)
    actions = {i["action"] for i in items}
    if workers and slots:
        first = "dispatch"
    elif direct:
        first = "direct"
    elif "stop" in actions:
        first = "stop"
    elif "reserve" in actions:
        first = "reserve"
    elif "review" in actions:
        first = "review"
    else:
        first = "wait"
    short = {}
    if inline_direct and direct and selective:
        short["direct_packets"] = _direct_packets(results, direct)
    if selective:
        short["review"] = [item["index"] for item in items if item["action"] == "review"]
        # Não replique na conversa os recibos sem pendência. Os índices continuam os de entrada.
        items = [item for item in items if item["action"] != "review"]
    return {
        **short,
        "next": first,
        "start": workers[:slots],
        "direct": direct,
        "queue": workers[slots:],
        "items": items,
        "failed": failed,
        "verified": False,
    }


def direct_view(packet):
    """Projeção mínima para o próprio coordenador, sem resumir texto, fontes ou critérios."""
    ctx = dict(packet["context"])
    for key in ("role", "code_access"):
        if ctx.get(key) == packet[key]:
            ctx.pop(key, None)
    if ctx.get("responsibilities") == [packet["responsibility"]]:
        ctx.pop("responsibilities")
    for key in ("reads", "truncated", "sources_omitted", "sources", "skills", "tools"):
        if key in ctx and ctx[key] in (False, 0, []):
            ctx.pop(key)
    # A identidade da reserva permanece no recibo local. A revisão e o escopo seguem visíveis.
    return {**{k: v for k, v in packet.items() if k not in ("id", "agent", "context")}, "context": ctx}


def prioritize(results, workers):
    """Inicie primeiro os itens de risco alto e os que ainda têm verificações a cumprir."""

    def order(index):
        result = results[index]
        packet = result["reservation"]["packet"]
        return (result.get("risk") != "high", packet["code_access"] != "scoped-edit")

    return sorted(workers, key=order)
