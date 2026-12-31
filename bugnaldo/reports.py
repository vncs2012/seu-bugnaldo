"""Converta relatos em avanços locais, sem expor tickets ao coordenador."""

import json
from pathlib import Path

from . import orchestration, qa_reuse, workspace

_REQUIRED = {"repo", "team", "state", "outbox", "index", "instance", "result"}
_OPTIONAL = {"auto_context", "model", "edit_files", "tests", "qa_tests", "usage_file", "usage_session"}


def _ticket(item):
    index = item["index"]
    if type(index) is not int or not 0 <= index < 32:
        raise ValueError("Índice de reserva inválido.")
    repo = Path(item["repo"]).expanduser().resolve(strict=True)
    box = workspace.external(Path(item["outbox"]), repo)
    state = workspace.read_json(workspace.external(Path(item["state"]), repo))
    receipt = workspace.read_json(box / f"{index}.json")
    reservation = receipt.get("reservation")
    if not isinstance(reservation, dict) or reservation.get("packet_file") != f"{index}.packet.json":
        raise ValueError("O recibo não possui a reserva esperada.")
    packet = workspace.read_json(box / f"{index}.packet.json")
    try:
        step = state["steps"][packet["id"]]
        if (
            state["project"] == workspace.project_id(repo)
            and step["status"] == "running"
            and step["revision"] == packet["revision"]
            and step["ticket"] == reservation["ticket"]
            and step["metrics"]["role"] == packet["role"]
        ):
            return workspace.clean(step["ticket"])
    except (TypeError, KeyError):
        pass
    raise ValueError("Reserva encerrada, inválida ou de outra execução. Confira o estado.")


def _list(item, field):
    values = item.get(field, [])
    if not isinstance(values, list):
        raise ValueError(f"Informe uma lista em {field}.")
    return values


def operation(item):
    """O cliente fornece os vínculos e permissões. Só result contém dados do agente."""
    if not isinstance(item, dict) or not _REQUIRED <= item.keys() <= _REQUIRED | _OPTIONAL:
        raise ValueError("Campos inválidos no relato.")
    for key in ("repo", "team", "state", "outbox", "usage_file", "usage_session"):
        if key in item and (not isinstance(item[key], str) or not item[key] or "\0" in item[key]):
            raise ValueError("Caminho inválido no relato.")
    if "auto_context" in item and type(item["auto_context"]) is not bool:
        raise ValueError("auto_context deve ser booleano.")
    if not qa_reuse.valid_instance(item["instance"]):
        raise ValueError("Instância inválida no relato.")
    result = item["result"]
    if not isinstance(result, dict) or set(result) - {"summary", "outcome", "evidence"}:
        raise ValueError("Somente outcome, summary e evidence são aceitos no resultado.")
    checked = orchestration.checked_result(result)
    args = ["advance", "--ticket=" + _ticket(item)]
    for key in ("repo", "team", "state", "instance", "usage_file", "usage_session"):
        if key in item:
            args.append("--" + key.replace("_", "-") + "=" + item[key])
    if "model" in item:
        args.append("--model=" + workspace.clean(item["model"]))
    args.extend(["--outcome=" + checked["outcome"], "--summary=" + checked["summary"]])
    args.extend("--evidence=" + text for text in checked["evidence"])
    if checked["outcome"] != "passed":
        return args
    args.extend(["--reserve", "--brief"])
    if item.get("auto_context"):
        args.append("--auto-context")
    files = _list(item, "edit_files")
    tests, qa = _list(item, "tests"), _list(item, "qa_tests")
    if files:
        if tests or qa or not all(isinstance(f, str) and f for f in files):
            raise ValueError("Separe a autorização de edição dos testes de revisão.")
        args.append("--allow-edit")
        args.extend("--file=" + f for f in files)
    if tests or qa:
        args.append("--tester-plan")
        for flag, commands in (("--review-test=", tests), ("--qa-test=", qa)):
            args.extend(flag + json.dumps(cmd, ensure_ascii=False) for cmd in commands)
    return args
