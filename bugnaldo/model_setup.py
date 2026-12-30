"""Parte opcional da entrevista. O catálogo é uma cópia local, nunca um caminho a reabrir."""

from . import model_interview as questions
from . import model_preview, policy
from .revision import digest


class ModelSetup:
    def __init__(self, models, existing, answers):
        self.existing = existing
        self.answers = answers
        self.enabled = models is not None or existing is not None
        # {} pede IDs pela conversa. Ausência de opção reutiliza o catálogo da equipe.
        self.catalog = (existing or {}).get("model_policy") if models is None else models or None

    def restore(self, state, models):
        if state.get("type") == "interview-v1" and self.existing is None:
            if any(key in self.answers for key in questions.KEYS):
                raise ValueError("Respostas de modelos exigem um rascunho da entrevista de modelos.")
            return
        if (
            state.get("type") != "interview-v2"
            or state.get("source") != (digest(self.existing) if self.existing is not None else None)
            or state.get("digest") != digest({k: v for k, v in state.items() if k != "digest"})
        ):
            raise ValueError("O rascunho mudou ou pertence a outra entrevista ou equipe.")
        saved = policy.catalog(state["catalog"]) if "catalog" in state else None
        if models and saved is None and "models" not in self.answers:
            saved = models
        if models and saved != models:
            raise ValueError("O catálogo mudou. Retome sem --models ou inicie outro rascunho.")
        self.enabled = True
        self.catalog = saved

    def draft(self, project):
        state = {"type": "interview-v1", "project": project, "answers": self.answers}
        if self.enabled:
            state["type"] = "interview-v2"
            if self.catalog:
                state["catalog"] = self.catalog
            if self.existing is not None:
                state["source"] = digest(self.existing)
            state["digest"] = digest(state)
        return state

    def _effective(self):
        value = self.answers.get("models")
        if value and value != "client":
            return questions.parse_models(value)
        return self.catalog

    def record(self, key, value):
        answers = self.answers
        if key == "models" and self.catalog:
            raise ValueError("O catálogo já foi fornecido. Para manter o cliente, use preference=padrão.")
        if key == "budget" and value == "catalog" and "token_budget" not in (self.catalog or {}):
            raise ValueError("O catálogo não tem limite. Informe um número de tokens ou sem limite.")
        if key == "confirm_models" and not questions.preview(answers, self._effective()):
            raise ValueError("Antes de confirmar, informe os modelos, a preferência e o orçamento.")
        if key == "models" and key in answers and answers[key] != value:
            for field in ("preference", "budget"):
                answers.pop(field, None)
        if key == "preference" and value == "client":
            answers.pop("budget", None)
        if key != "confirm_models" and answers.get(key) != value:
            answers.pop("confirm_models", None)
        self.enabled = True
        answers[key] = value

    def propose(self, status, team):
        """Anexa a prévia e só entrega a política confirmada para a proposta final."""
        catalog = self._effective()
        answers = self.answers
        step = questions.next_question(
            answers, catalog=catalog, signals=status["inferred"]["risk_signals"], mode=team["mode"]
        )
        status["next"] = step
        if step:
            status["next_steps"] = ["Responda à próxima pergunta de modelos."]
            if step["key"] == "preference":
                model_preview.compare(step, team, catalog)
            if step["key"] == "budget":
                model_preview.budget_hint(
                    step, team, catalog, answers["preference"], status["inferred"]["risk_signals"]
                )
            if step["key"] == "confirm_models":
                candidate = questions.preview(answers, catalog)
                status["model_preview"] = model_preview.preview(team, candidate)
            return None
        status["next_steps"] = ["Confira a equipe e use --out para salvar uma nova proposta."]
        result = dict(team)
        if approved := questions.build(answers, catalog):
            result["model_policy"] = policy.catalog(approved)
            status["model_decision"] = "confirmed"
            status["model_preview"] = model_preview.preview(team, approved)
        elif answers.get("confirm_models") == "no":
            status["model_decision"] = "declined"
            if self.existing is not None:
                status["next_steps"] = ["A equipe anterior será mantida."]
        else:
            result.pop("model_policy", None)
            status["model_decision"] = "client"
        return result
