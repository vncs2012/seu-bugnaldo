"""Seleção determinística de modelo a partir do catálogo e dos agregados locais."""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from math import sqrt

_RISK_FLOOR = {"low": 1, "normal": 2, "high": 3}
_PREFERENCE_REASONS = {
    "balanced": "economy",
    "economic": "preference_economic",
    "quality": "preference_quality",
}
_MIN_SAMPLE = 8
_MIN_PASS_RATE = Fraction(3, 4)
_MIN_MEASUREMENT_COVERAGE = Fraction(3, 4)
_MAX_RELATIVE_CONSUMPTION = Fraction(4, 5)


@dataclass
class _Evidence:
    passed: int = 0
    failed: int = 0
    reworked: int = 0
    measured: int = 0
    tokens: int = 0

    @property
    def samples(self):
        return self.passed + self.failed + self.reworked

    def quality_interval(self):
        if self.samples < _MIN_SAMPLE:
            return None
        # Intervalo de Wilson de 95% para aprovação sem retrabalho.
        rate = self.passed / self.samples
        z = 1.96
        adjustment = z**2 / self.samples
        center = rate + adjustment / 2
        margin = z * sqrt((rate * (1 - rate) + adjustment / 4) / self.samples)
        return (center - margin) / (1 + adjustment), (center + margin) / (1 + adjustment)

    def consumption(self):
        if (
            min(self.samples, self.measured) < _MIN_SAMPLE
            or self.measured < self.samples * _MIN_MEASUREMENT_COVERAGE
        ):
            return None
        return Fraction(self.tokens, self.measured)


def _evidence(history, *, agent, role, risk, models):
    by_model = defaultdict(_Evidence)
    for row in history:
        if (row["agent"], row["role"], row["risk"]) != (agent, role, risk) or row["model"] not in models:
            continue
        stats = by_model[row["model"]]
        stats.passed += row["passed"]
        stats.failed += row["failed"]
        stats.reworked += row["reworked"]
        stats.measured += row["measured"]
        stats.tokens += row["tokens"]
    return by_model


def _rates_by_tier(models):
    # Só compara preços quando o tier inteiro usa a mesma base. Sem a
    # distribuição dos tokens, a maior tarifa fornece um limite superior.
    unpriced = {model["tier"] for model in models if not model.get("rates")}
    return {
        model["id"]: Fraction(1) if model["tier"] in unpriced else max(map(Fraction, model["rates"]))
        for model in models
    }


def _ranking(preference, models, rates):
    if preference == "economic":
        # Todos os tiers precisam estar na mesma base para comparar reservas.
        priced = all(model.get("rates") for model in models)
        return lambda model: (
            model["reserve"] * (rates[model["id"]] if priced else 1),
            model["tier"],
            model["id"],
        )
    tier_order = -1 if preference == "quality" else 1
    return lambda model: (tier_order * model["tier"], model["reserve"] * rates[model["id"]], model["id"])


def _better_consumption(contender, current, evidence, rates):
    if contender["tier"] != current["tier"]:
        return False
    contender_id, current_id = contender["id"], current["id"]
    contender_stats, current_stats = evidence[contender_id], evidence[current_id]
    contender_usage, current_usage = contender_stats.consumption(), current_stats.consumption()
    if contender_usage is None or not current_usage or not rates[current_id]:
        return False
    contender_rate = Fraction(contender_stats.passed, contender_stats.samples)
    current_rate = Fraction(current_stats.passed, current_stats.samples)
    return (
        contender_rate >= current_rate >= _MIN_PASS_RATE
        and current_usage * rates[current_id] > 0
        and contender_usage * rates[contender_id]
        <= current_usage * rates[current_id] * _MAX_RELATIVE_CONSUMPTION
    )


def _viable_models(models, intervals):
    return [
        model
        for model in models
        if intervals[model["id"]] is None or intervals[model["id"]][1] >= _MIN_PASS_RATE
    ] or models


def _first_attempt(models, evidence, intervals, rates, ranking, preference_reason):
    baseline = min(models, key=ranking)
    viable = _viable_models(models, intervals)
    selected = min(viable, key=ranking)
    reference = intervals[selected["id"]]
    if reference is not None:
        better_quality = [
            model
            for model in viable
            if intervals[model["id"]] is not None and intervals[model["id"]][0] > reference[1]
        ]
        if better_quality:
            return min(better_quality, key=ranking), "history_quality"
    cheaper = [model for model in viable if _better_consumption(model, selected, evidence, rates)]
    if cheaper:
        return min(cheaper, key=ranking), "history_consumption"
    return selected, "history_avoid" if selected != baseline else preference_reason


def choose(
    models, *, role, risk, agent, retry, history, remaining=None, previous=None, preference="balanced"
):
    """Devolve o ID, o tier, a reserva e o motivo estruturado da seleção."""
    if not isinstance(preference, str) or preference not in _PREFERENCE_REASONS:
        raise ValueError("Preferência inválida para selecionar um modelo.")
    if risk not in _RISK_FLOOR:
        raise ValueError("Risco inválido para selecionar um modelo.")
    eligible = [
        model
        for model in models
        if model["tier"] >= _RISK_FLOOR[risk] and (not model["roles"] or role in model["roles"])
    ]
    if not eligible:
        raise ValueError("Nenhum modelo atende ao papel e ao piso de risco.")
    affordable = [model for model in eligible if remaining is None or model["reserve"] <= remaining]
    if not affordable:
        raise ValueError("O saldo de tokens é insuficiente para a reserva de um modelo apto.")
    evidence = _evidence(
        history, agent=agent, role=role, risk=risk, models={model["id"] for model in affordable}
    )
    rates = _rates_by_tier(affordable)
    ranking = _ranking(preference, affordable, rates)
    preference_reason = _PREFERENCE_REASONS[preference]
    intervals = {model["id"]: evidence[model["id"]].quality_interval() for model in affordable}
    selected, reason = _first_attempt(affordable, evidence, intervals, rates, ranking, preference_reason)
    if retry:
        prior = next((m["tier"] for m in models if m["id"] == previous), selected["tier"])
        floor = max(selected["tier"], prior)
        candidates = [model for model in affordable if model["tier"] >= floor]
        if candidates:
            # Preserve o piso da repetição ao descartar uma escalada com falhas comprovadas.
            if preference != "balanced":
                candidates = _viable_models(candidates, intervals)
            upgrades = [model for model in candidates if model["tier"] > floor]
            selected, _ = _first_attempt(
                upgrades or candidates, evidence, intervals, rates, ranking, preference_reason
            )
        reason = "retry_escalation" if selected["tier"] > prior else "retry_available"
    evidence_note = {}
    if reason.startswith("history_"):
        baseline = min(affordable, key=ranking)["id"]
        stats = evidence[baseline]
        evidence_note["baseline"] = {"model": baseline, "samples": stats.samples, "passed": stats.passed}
    return {
        **evidence_note,
        "model": selected["id"],
        "reserve": selected["reserve"],
        "tier": selected["tier"],
        "reason": reason,
        "samples": evidence[selected["id"]].samples,
    }
