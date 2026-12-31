"""Projeção opcional do pacote de uma reserva. Não decide o resultado da revisão."""

from .agenda import direct_view


def _fixed(checks):
    """Só comprima a comparação comum e completa. Preserve exceções na íntegra."""
    before, after = checks["base"], checks["candidate"]
    base, candidate = before["counts"], after["counts"]
    fields = {"total", "passed", "failed", "skipped"}
    if not (
        set(base) == set(candidate) == fields
        and all(type(n) is int and n >= 0 for row in (base, candidate) for n in row.values())
        and base["skipped"] == candidate["skipped"] == candidate["failed"] == 0
        and base["failed"] > 0
        and base["passed"] + base["failed"] == base["total"] == candidate["total"] == candidate["passed"]
    ):
        return False
    size = len(before["commands"])
    # Não oculte falhas individuais, erros de infraestrutura ou novos campos do protocolo.
    return 1 <= size <= 8 and checks == {
        "status": "passed",
        "base": {"status": "failed", "commands": [{"status": "failed", "exit_code": 1}] * size, "counts": base},
        "candidate": {
            "status": "passed",
            "commands": [{"status": "passed", "exit_code": 0}] * size,
            "counts": candidate,
        },
        "differences": {
            "status": "fixed",
            "commands": ["fixed"] * size,
            "counts": {key: candidate[key] - base[key] for key in fields},
        },
    }


def _evidence(context, scope):
    review = context.get("review", {})
    signal = review.get("signal", {})
    if not (
        signal.get("reuse") is True and signal.get("action") == "review"
        and signal.get("reasons") == [] and signal.get("depth") == review.get("depth")
        and review.get("depth") in ("focused", "standard", "deep")
        and review.get("checks_reusable") is True and review.get("rerun_checks") is False
        and review.get("coverage_complete") is True and review.get("scope_gaps") == 0
        and review.get("review_paths") == scope and scope
        and review.get("complexity", {}).get("unknown_files") == 0
        and review.get("recommendations") == ["reuse_passed_comparison_without_rerunning_checks"]
        and review.get("diff_check", "passed") == "passed"
        and set(review) - {"diff_check"} == {"signal", "depth", "checks_reusable", "rerun_checks", "coverage_complete",
                            "scope_gaps", "review_paths", "complexity", "recommendations"}
        and set(signal) == {"action", "depth", "reuse", "reasons"}
        and context.get("functional", {}).get("status", "covered") == "covered"
    ):
        return
    checks = context.get("checks")
    if not checks or not _fixed(checks):
        return
    context.pop("checks")
    context["review"] = {
        "depth": signal["depth"],
        "complexity": review["complexity"],
        "scope_complete": True,
        "reuse": True,
        **({"diff_check": review["diff_check"]} if "diff_check" in review else {}),
        "fixed_commands": len(checks["candidate"]["commands"]),
        "base_failed": checks["base"]["counts"]["failed"],
        "candidate_passed": checks["candidate"]["counts"]["passed"],
        "skipped": 0,
    }


def project(packet):
    """Mantenha regras, identidade de revisão, escopo, código, fontes e alertas."""
    view = direct_view(packet)
    ctx = view["context"]
    if ctx.get("instructions") == []:
        del ctx["instructions"]
    if packet["role"] == "tester" and packet["code_access"] == "read-only":
        try:
            _evidence(ctx, packet["scope"])
        except (AttributeError, KeyError, TypeError):
            # Um formato de prova desconhecido nunca vira sinal de reuso.
            return view
    return view
