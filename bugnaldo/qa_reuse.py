"""Continuação opcional do QA no cliente, com reserva e relato próprios."""

import re

from . import policy
from .telemetry import validate_usage

_CLIENT_CHANNELS = {"client-brief", "client-profile"}
_INSTANCE = re.compile(r"[a-zA-Z0-9_./:-]{1,150}")
_OUTCOMES = {"passed", "blocked", "failed"}


def valid_instance(value):
    return isinstance(value, str) and _INSTANCE.fullmatch(value) is not None


def preparation_key(layout, key):
    step = layout[key]
    return next(
        (
            k
            for k, spec in layout.items()
            if spec["phase"] == "preparation"
            and spec["role"] == step["role"]
            and spec["code_access"] == "read-only"
        ),
        None,
    )


def compatible_preparation(state, layout, key, validation):
    step = layout[key]
    if (
        state["request"].get("reuse_qa") is not True
        or not step.get("reuse_qa")
        or step["phase"] != "validation"
        or step["code_access"] != "read-only"
        or state.get("correction")
        or validation["channel"] not in _CLIENT_CHANNELS
    ):
        return None
    prep = state["steps"].get(preparation_key(layout, key))
    if not prep or prep["status"] != "passed" or prep["channel"] != validation["channel"]:
        return None
    model = prep["metrics"].get("actual_model")
    planned = validation["metrics"].get("model")
    if not model or (planned is not None and planned != model):
        return None
    policy.identifier(model)
    if not valid_instance(prep["instance"]):
        return None
    return prep


def validate_instances(state, layout):
    """Valida todos os IDs, inclusive os de reservas e relatos arquivados."""
    history = state["history"]
    if len(history) > 32:
        raise ValueError("Histórico de tentativas inválido.")
    ordinary = set()
    continued = []
    attempts = [(row["id"], row, index) for index, row in enumerate(history)]
    attempts.extend((key, row, None) for key, row in state["steps"].items())
    for key, row, index in attempts:
        phase = row["status"]
        if key not in layout or (index is not None and phase not in _OUTCOMES | {"running"}):
            raise ValueError("Histórico de tentativas inválido.")
        if phase not in _OUTCOMES:
            if "instance" in row:
                raise ValueError("Instância sem relato correspondente.")
        elif not valid_instance(row["instance"]):
            raise ValueError("Identificador inválido no relato.")
        if "resume_instance" in row:
            continued.append((key, row, index))
        elif phase in _OUTCOMES:
            instance = row["instance"]
            if instance in ordinary:
                raise ValueError("Instância repetida no histórico ou nos relatos.")
            ordinary.add(instance)

    if not continued:
        return
    if len(continued) != 1:
        raise ValueError("Somente uma validação pode retomar o roteiro.")
    key, row, index = continued[0]
    prep = compatible_preparation(state, layout, key, row)
    if not prep or row["resume_instance"] != prep["instance"]:
        raise ValueError("Continuação de QA incompatível com o roteiro.")
    if row["status"] == "running":
        if history:
            raise ValueError("Reserva de continuação incompatível com as tentativas anteriores.")
        return
    prior = history if index is None else history[:index]
    dependencies = {key, preparation_key(layout, key), *layout[key]["depends_on"]}
    if (
        row["status"] not in _OUTCOMES
        or row["instance"] != prep["instance"]
        or row["revision"] != state["snapshot"]["revision"]
        or row["metrics"].get("actual_model") != prep["metrics"]["actual_model"]
        or any(item["id"] in dependencies for item in prior)
    ):
        raise ValueError("Relato da continuação de QA incompatível com o roteiro.")


def delta(preparation, counts):
    baseline = preparation["metrics"].get("usage")
    if (
        preparation["metrics"].get("usage_source") != "session"
        or not isinstance(baseline, dict)
        or not isinstance(counts, dict)
        or not {"input_tokens", "output_tokens"} <= baseline.keys()
        or baseline.keys() != counts.keys()
        or validate_usage(baseline) != baseline
        or validate_usage(counts) != counts
    ):
        raise ValueError("A validação retomada exige contadores da mesma sessão já medidos no roteiro.")
    result = {field: count - baseline[field] for field, count in counts.items()}
    if validate_usage(result) != result or not (result["input_tokens"] or result["output_tokens"]):
        raise ValueError("Os contadores da sessão são incompatíveis com o total registrado no roteiro.")
    return result
