"""Preparação opcional de uma revisão independente na revisão reservada."""

import json

from .revision import snapshot


def options(parser):
    parser.add_argument("--tester-plan", action="store_true", help="preparar revisão para o tester reservado")
    parser.add_argument(
        "--review-test",
        action="append",
        default=[],
        metavar="ARGV",
        help="comando autorizado em array JSON, executado no HEAD e no candidato",
    )
    parser.add_argument("--review-timeout", type=int, default=60, help="segundos por teste")


def validate(a):
    if a.tester_plan and getattr(a, "chain", False):
        raise ValueError("Não combine --chain com --tester-plan.")
    if not a.tester_plan:
        if a.review_test or a.review_timeout != 60:
            raise ValueError("Use --tester-plan para configurar testes.")
        return
    if not a.reserve or not 1 <= a.review_timeout <= 300 or len(a.review_test) > 8:
        raise ValueError("Use --reserve, até 8 testes e prazo de 1 a 300 segundos.")
    a.commands = []
    for raw in a.review_test:
        try:
            argv = json.loads(raw)
        except (ValueError, RecursionError):
            argv = None
        if (
            not isinstance(argv, list)
            or not argv
            or len(raw) > 4096
            or any(not isinstance(s, str) or not s or "\x00" in s for s in argv)
        ):
            raise ValueError("Informe --review-test como array JSON de argumentos.")
        if argv not in a.commands:
            a.commands.append(argv)


def prepare(a, repo, state, packet):
    from .review_plan import review_plan
    from .test_probe import probe

    if packet["role"] != "tester" or packet["code_access"] != "read-only":
        raise ValueError("O plano requer uma reserva de tester em leitura.")
    checks = probe(repo, a.commands, timeout=a.review_timeout) if a.commands else None
    context = packet["context"]
    if hint := guidance(state, packet, a.review_risk):
        context["review_history"] = hint
    context["review"] = review_plan(repo, packet["scope"], a.review_risk, checks)
    if getattr(a, "execution_mode", None):
        from .review_signals import signals

        review = context["review"]
        signal = signals(checks, review, a.execution_mode)
        review.update(
            depth=signal["depth"], checks_reusable=signal["reuse"], rerun_checks=not signal["reuse"]
        )
        if not signal["reuse"]:
            review["recommendations"] = [x for x in review["recommendations"] if not x.startswith("reuse_")]
        review["signal"] = signal
        if a.compact:
            for field in ("recommendations", "request_excerpts_on_demand", "rerun_checks"):
                review.pop(field, None)
    if checks is not None:
        if a.compact:
            for side in ("base", "candidate"):
                checks[side]["commands"] = [
                    {key: item[key] for key in ("status", "exit_code", "reason") if key in item}
                    for item in checks[side]["commands"]
                ]
            checks["differences"]["commands"] = [item["status"] for item in checks["differences"]["commands"]]
        context["checks"] = checks
    if snapshot(repo, packet["scope"])["revision"] != packet["revision"]:
        raise ValueError("Checkout alterado durante os testes. Descarte as evidências.")


def guidance(state, packet, risk):
    """Somente histórico da equipe carregado pela política e compatível com a reserva."""
    history = state["request"].get("policy", {}).get("history", [])
    model = state["steps"][packet["id"]]["metrics"].get("model")
    for row in history:
        if (row["agent"], row["role"], row["model"], row["risk"]) != (packet["agent"], "tester", model, risk):
            continue
        if row.get("measured_sources", 0) >= 3:
            return {
                "p80_tokens": row["p80"],
                "samples": row["measured_sources"],
                "hint": "Agrupe leituras e investigue falhas e lacunas antes de repetir a suíte.",
            }
    return None
