"""Projeção opcional do pacote de uma reserva. Não decide o resultado da revisão."""

import json

from .agenda import direct_view


def _comparison(checks):
    """Só resuma comandos e contagens canônicos, sem esconder sinais de regressão."""
    before, after = checks["base"], checks["candidate"]
    base, candidate = before["counts"], after["counts"]
    fields = {"total", "passed", "failed", "skipped"}
    if not (
        set(base) == set(candidate) == fields
        and all(type(n) is int and n >= 0 for row in (base, candidate) for n in row.values())
        and base["skipped"] == candidate["skipped"] == candidate["failed"] == 0
        and base["passed"] + base["failed"] == base["total"] == candidate["total"] == candidate["passed"]
        and candidate["passed"] > 0
    ):
        return False
    commands = before["commands"]
    size = len(commands)
    if not 1 <= size <= 8:
        return False
    # A mesma execução pode conter correções e comandos que já passavam no HEAD.
    failed = [item["status"] == "failed" for item in commands]
    if any(failed) != bool(base["failed"]) or sum(failed) > base["failed"]:
        return False
    expected = {
        "status": "passed",
        "base": {
            "status": "failed" if any(failed) else "passed",
            "commands": [{"status": "failed" if x else "passed", "exit_code": int(x)} for x in failed],
            "counts": base,
        },
        "candidate": {
            "status": "passed",
            "commands": [{"status": "passed", "exit_code": 0}] * size,
            "counts": candidate,
        },
        "differences": {
            "status": "fixed" if any(failed) else "unchanged",
            "commands": ["fixed" if x else "unchanged" for x in failed],
            "counts": {key: candidate[key] - base[key] for key in fields},
        },
    }
    # Não confundir booleanos com códigos de saída e contagens inteiras.
    return json.dumps(expected, sort_keys=True) == json.dumps(checks, sort_keys=True)


def _evidence(context, scope):
    review = context.get("review", {})
    signal = review.get("signal", {})
    if not (
        signal.get("reuse") is True and signal.get("action") == "review"
        and signal.get("reasons") == [] and signal.get("depth") == review.get("depth")
        and review.get("depth") in ("focused", "standard", "deep")
        and review.get("checks_reusable") is True and review.get("rerun_checks") is False
        and review.get("coverage_complete") is True and type(review.get("scope_gaps")) is int
        and review["scope_gaps"] == 0
        and review.get("review_paths") == scope and scope
        and type(review.get("complexity", {}).get("unknown_files")) is int
        and review["complexity"]["unknown_files"] == 0
        and review.get("recommendations") == ["reuse_passed_comparison_without_rerunning_checks"]
        and review.get("diff_check") == "passed"
        and set(review) - {"diff_check"} == {"signal", "depth", "checks_reusable", "rerun_checks", "coverage_complete",
                            "scope_gaps", "review_paths", "complexity", "recommendations"}
        and set(signal) == {"action", "depth", "reuse", "reasons"}
        and ("functional" not in context or (
            context["functional"].get("status") == "covered"
            and set(context["functional"]) == {"status", "passed"}
            and type(context["functional"].get("passed")) is int and context["functional"]["passed"] > 0
        ))
    ):
        return
    checks = context.get("checks")
    if not checks or not _comparison(checks):
        return
    fixed = checks["differences"]["commands"].count("fixed")
    context.pop("checks")
    context["review"] = {
        "depth": signal["depth"],
        "complexity": review["complexity"],
        "scope_complete": True,
        "reuse": True,
        "rerun_checks": False,
        "diff_check": "passed",
        "fixed_commands": fixed,
        "checked_commands": len(checks["candidate"]["commands"]),
        "base_failed": checks["base"]["counts"]["failed"],
        "candidate_passed": checks["candidate"]["counts"]["passed"],
        "skipped": 0,
    }
    return True


def project(packet):
    """Mantenha regras, identidade de revisão, escopo, código, fontes e alertas."""
    view = direct_view(packet)
    ctx = view["context"]
    if packet.get("scope"):
        view["navigation"] = (
            "Comece por scope e pelos arquivos anexados. Não liste a árvore. "
            "Confira instruções aplicáveis e busque só dependências ou testes necessários por nome."
        )
    if ctx.get("instructions") == []:
        del ctx["instructions"]
    if packet["role"] == "tester" and packet["code_access"] == "read-only" and packet.get("revision"):
        try:
            if _evidence(ctx, packet["scope"]):
                view["validation"] = (
                    "Reutilize a suíte e o diff --check desta revisão. Não repita. "
                    "Revise o diff e o aceite. Teste lacunas com casos próprios. "
                    "Se a revisão mudar ou a prova divergir, pare e peça nova validação."
                )
        except (AttributeError, KeyError, TypeError):
            # Um formato de prova desconhecido nunca vira sinal de reuso.
            return view
    return view
