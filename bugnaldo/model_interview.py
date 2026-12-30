"""Perguntas e respostas da política local de modelos."""

import re
import unicodedata
from copy import deepcopy

from . import policy
from .workspace import clean

KEYS = ("models", "preference", "budget", "confirm_models")

_CLIENT = {"client", "cliente", "cliente padrao", "modelo do cliente", "padrao", "padrao do cliente"}
_PREFERENCES = {
    "economic": (
        "Econômico",
        "Prioriza o menor custo previsto. Sem todos os preços, prefere a menor reserva.",
    ),
    "balanced": ("Equilibrado", "Ajusta o nível do modelo ao risco da tarefa."),
    "quality": ("Qualidade", "Prefere o nível mais alto que cabe no saldo."),
    "client": ("Padrão do cliente", "Deixa a seleção de modelos com o cliente."),
}
_ANSWERS = {
    "preference": {
        "economic": {
            "economic",
            "economia",
            "economica",
            "economico",
            "priorizar economia",
            "custo",
            "menor custo",
            "economizar",
        },
        "balanced": {"balanced", "equilibrada", "equilibrado", "equilibrio"},
        "quality": {"quality", "qualidade", "priorizar qualidade"},
        "client": _CLIENT,
    },
    "budget": {
        "catalog": {"catalog", "catalogo", "limite do catalogo", "usar o limite do catalogo"},
        "unlimited": {"unlimited", "ilimitado", "sem limite", "sem orcamento", "sem teto"},
    },
    "confirm_models": {
        "yes": {"yes", "sim", "confirmar", "confirmo", "aceitar", "aceito"},
        "no": {"no", "nao", "recusar", "recuso", "descartar", "rejeitar"},
    },
}
_ERRORS = {
    "preference": "Escolha econômico, equilibrado, qualidade ou padrão do cliente.",
    "budget": "Informe um inteiro positivo, catálogo ou sem limite.",
    "confirm_models": "Responda sim ou não.",
}


def _fold(value):
    folded = unicodedata.normalize("NFKD", value.casefold().rstrip("."))
    return " ".join("".join(char for char in folded if not unicodedata.combining(char)).split())


def _positive_text(value, message):
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError(message)
    digits = value.lstrip("0")
    if not digits or len(digits) > 19:
        raise ValueError(message)
    return policy.positive(int(digits))


def parse_models(value) -> dict:
    """Valida os modelos informados pelo usuário e normaliza o catálogo."""
    value = clean(value, limit=12 * 1024)
    models = []
    for entry in value.split(","):
        parts = entry.rsplit(":", 2)
        if len(parts) != 3:
            raise ValueError("Use id:nível:reserva em cada modelo, separado por vírgula.")
        model_id, tier, reserve = (part.strip() for part in parts)
        models.append(
            {
                "id": model_id,
                "tier": _positive_text(tier, "O nível deve ser 1, 2 ou 3."),
                "reserve": _positive_text(reserve, "Informe uma reserva inteira positiva."),
            }
        )
    return policy.catalog({"models": models})


def validate(key, answer) -> str:
    """Normaliza uma resposta para uso no rascunho."""
    if key == "models":
        value = clean(answer, limit=12 * 1024)
        if _fold(value) in _CLIENT:
            return "client"
        return ",".join(f"{m['id']}:{m['tier']}:{m['reserve']}" for m in parse_models(value)["models"])
    if key not in _ANSWERS:
        raise ValueError("Resposta desconhecida. Consulte as perguntas sobre modelos.")
    value = _fold(clean(answer))
    for canonical, aliases in _ANSWERS[key].items():
        if value in aliases:
            return canonical
    if key == "budget":
        return str(_positive_text(value, _ERRORS[key]))
    raise ValueError(_ERRORS[key])


def _options(choices):
    return [{"value": value, "label": label, "reason": reason} for value, (label, reason) in choices.items()]


def _budget_options(catalog):
    choices = {}
    if "token_budget" in catalog:
        choices["catalog"] = ("Catálogo", f"Usa o limite de {catalog['token_budget']} tokens por tarefa.")
    choices["unlimited"] = ("Sem limite", "Mantém as reservas por chamada sem um teto por tarefa.")
    return _options(choices)


def preview(answers, catalog) -> dict | None:
    """Política provisória para mostrar antes de pedir confirmação."""
    if catalog is None or answers.get("models") == "client":
        return None
    preference = answers.get("preference")
    if preference not in ("economic", "balanced", "quality") or "budget" not in answers:
        return None
    budget = answers["budget"]
    candidate = {"models": deepcopy(catalog["models"]), "preference": preference}
    if budget == "catalog":
        if "token_budget" not in catalog:
            return None
        candidate["token_budget"] = catalog["token_budget"]
    elif budget != "unlimited":
        candidate["token_budget"] = int(validate("budget", budget))
    return candidate


def build(answers, catalog) -> dict | None:
    """Entrega a política apenas após confirmação explícita."""
    if answers.get("confirm_models") != "yes":
        return None
    return preview(answers, catalog)


def next_question(answers, *, catalog, signals, mode) -> dict | None:
    """Propõe a próxima pergunta da conversa de modelos."""
    if answers.get("models") == "client" or answers.get("preference") == "client":
        return None
    if catalog is None:
        return {
            "key": "models",
            "question": "Quais modelos estão autorizados? Use leve:1:500,forte:3:1500 ou diga padrão.",
            "context": "Informe ID, nível (1 leve, 2 intermediário, 3 avançado) e reserva de tokens por chamada. Os nomes são fictícios.",
            "options": _options({"client": _PREFERENCES["client"]}),
        }
    if "preference" not in answers:
        if "preference" in catalog:
            value, reason = (
                catalog["preference"],
                "O catálogo já tem uma preferência. Confirme se deseja mantê-la.",
            )
        elif signals:
            value, reason = (
                "quality",
                f"O projeto menciona {signals[0]}. Confira se faz sentido priorizar níveis altos.",
            )
        elif mode == "economic":
            value, reason = "economic", "Sem sinais de risco, vale priorizar o custo previsto."
        elif mode == "rigorous":
            value, reason = "quality", "Modelos de nível mais alto reforçam as tarefas mais exigentes."
        else:
            value, reason = "balanced", "A preferência deixa o risco orientar a seleção."
        return {
            "key": "preference",
            "question": "O que você quer priorizar na seleção de modelos?",
            "context": "Esta preferência mantém o modo de validação da equipe.",
            "recommendation": {"value": value, "reason": reason},
            "options": _options(_PREFERENCES),
        }
    if "budget" not in answers or (answers["budget"] == "catalog" and "token_budget" not in catalog):
        return {
            "key": "budget",
            "question": "Qual é o limite de tokens por tarefa?",
            "context": "Informe um número inteiro positivo ou escolha uma das opções.",
            "options": _budget_options(catalog),
        }
    if "confirm_models" in answers:
        return None
    return {
        "key": "confirm_models",
        "question": "Confirma a política de modelos da prévia?",
        "options": _options(
            {
                "yes": ("Sim", "Usa a política mostrada na prévia."),
                "no": ("Não", "Descarta a proposta de política."),
            }
        ),
    }
