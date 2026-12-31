"""QA opcional com testes funcionais explícitos, vinculados ao candidato."""

import re

from . import planning
from .revision import digest
from .team import DEFAULTS, VERIFY_INSTRUCTION

_VISUAL = re.compile(
    r"\b(?:visual|layout|design|cores?|colors?|tipografia|css|responsiv\w*|responsive|acessibilidade|"
    r"accessibility|a11y|manual|usabilidade|usability|navegador|browser|screenshot|pixel\w*|renderizacao)\b"
)
_LOCAL = "local-qa"


def configure(team, request, plan):
    """Conserve o QA independente em risco alto, verificações subjetivas e papéis obrigatórios."""
    if request.get("adaptive_qa") is not True or request.get("mode") not in ("auto", "balanced"):
        raise ValueError("Use --adaptive-qa com --mode auto ou balanced.")
    description = planning._normalized(" ".join([plan["task"], *plan["acceptance"], *team["rules"]]))
    qa = next((r for r in team["roles"] if r["id"] == "qa"), {})
    phases = [(step["role"], step.get("phase")) for step in plan["steps"]]
    if not (
        plan["intent"] == "change"
        and plan["risk"] == "normal"
        and plan["adaptive"]["effective"] == "balanced"
        and phases == [("qa", "preparation"), ("dev", None), ("tester", None), ("qa", "validation")]
        and plan["agents"]["qa"]["origin"] == "generated"
        and plan["code_access"]["dev"] == "scoped-edit"
        and "qa" not in team["required"]
        and qa.get("mission") == next(mission for key, mission, _ in DEFAULTS if key == "qa")
        and qa.get("instructions") == [VERIFY_INSTRUCTION]
        and qa.get("capabilities") == ["qa"]
        and not qa.get("skills")
        and not qa.get("tools")
        and not any("qa" in source["roles"] for source in team["knowledge"])
        and not request.get("policy")
        and 1 <= len(request["scope"]) <= 2
        and 1 <= len(plan["acceptance"]) <= 8
        and all(0 < len(s.strip()) <= 500 and planning._safe_text(s) == s for s in request["accept"])
        and not planning.sensitive_scope(request["scope"])
        and not any(planning._SENSITIVE_PATH.search(s) for path in request["scope"] for s in path.split("/"))
        and not planning._LEAN_SENSITIVE.search(description)
        and not _VISUAL.search(description)
        and not re.search(r"\b(?:obrigator\w*|mandatory|human[oa]?|regulator\w*|compliance)\b", description)
        and not any(p.lower().endswith((".css", ".scss", ".less", ".svg")) for p in request["scope"])
    ):
        return
    plan["steps"] = plan["steps"][1:]
    plan["steps"][-1]["phase"] = "conditional"
    plan["adaptive"]["qa"] = "conditional"
    plan.pop("reuse_qa", None)


def assess(a, repo, state, packet):
    """Um comando distinto por critério, além da suíte técnica. Nunca persista argv ou saída."""
    from .test_probe import probe

    commands = getattr(a, "functional_commands", [])
    if not commands:
        return
    if not getattr(a, "conditional_qa", False):
        raise ValueError("Testes funcionais requerem uma tarefa com QA condicional.")
    criteria = state["request"]["accept"]
    if len(commands) != len(criteria):
        raise ValueError("Forneça um --qa-test distinto por critério, na mesma ordem.")
    context = packet["context"]
    checks = probe(repo, commands, timeout=a.review_timeout)
    before, after = checks["base"], checks["candidate"]
    eligible = (
        checks["status"] == "passed"
        and checks["differences"]["status"] == "fixed"
        and len(before["commands"]) == len(after["commands"]) == len(criteria)
        and all(
            b["status"] == "failed"
            and c["status"] == "passed"
            and b["counts"]["failed"] > 0
            and b["counts"]["skipped"] == c["counts"]["skipped"] == 0
            and b["counts"]["total"] == c["counts"]["total"] == c["counts"]["passed"] > 0
            for b, c in zip(before["commands"], after["commands"], strict=True)
        )
        and context["review"]["signal"]["reuse"]
        and context["checks"]["candidate"]["counts"]["skipped"] == 0
        and not state["history"]
        and not state.get("correction")
    )
    failed = any(c["status"] == "failed" for c in after["commands"])
    proof = {
        "status": "failed" if failed else "covered" if eligible else "independent",
        "revision": packet["revision"],
        "criteria": digest(criteria),
        "commands": [digest(cmd) for cmd in commands],
        "passed": after["counts"]["passed"],
    }
    state["steps"][packet["id"]]["functional"] = proof
    context["functional"] = {"status": proof["status"], "passed": proof["passed"]}


def local_result(state, layout, key, tester):
    """A prova local só vale depois do parecer independente do tester na mesma revisão."""
    proof = tester.get("functional")
    if not proof or tester["status"] != "passed" or layout[key]["role"] != "tester":
        return None
    if proof["status"] == "failed":
        raise ValueError("Teste funcional falhou. Registre failed ou blocked e investigue.")
    if proof["status"] != "covered" or state["history"] or state.get("correction"):
        return None
    criteria = state["request"]["accept"]
    if (
        proof["revision"] != state["snapshot"]["revision"]
        or proof["revision"] != tester["revision"]
        or proof["criteria"] != digest(criteria)
        or len(proof["commands"]) != len(criteria)
        or len(set(proof["commands"])) != len(criteria)
        or type(proof["passed"]) is not int
        or proof["passed"] < len(criteria)
        or not all(re.fullmatch("[a-f0-9]{64}", item) for item in proof["commands"])
    ):
        raise ValueError("Prova funcional incompatível com a revisão ou os critérios.")
    target = next((k for k, step in layout.items() if step["phase"] == "conditional"), None)
    if not target or key not in layout[target]["depends_on"]:
        raise ValueError("QA condicional fora do plano.")
    return target, {
        "status": "passed",
        "channel": _LOCAL,
        "instance": f"local-qa-{target}",
        "revision": proof["revision"],
        "metrics": {"role": "qa"},
        "result": {
            "outcome": "passed",
            "summary": f"QA local com {proof['passed']} testes funcionais aprovados no candidato.",
            "evidence": [
                f"Critério {i} · comando {cmd} · falhou na base e passou no candidato."
                for i, cmd in enumerate(proof["commands"], 1)
            ],
        },
    }


def validate(state, layout):
    for key, row in state["steps"].items():
        if row.get("channel") != _LOCAL:
            continue
        dep = next((k for k in layout[key]["depends_on"] if layout[k]["role"] == "tester"), None)
        if not dep or local_result(state, layout, dep, state["steps"][dep]) != (key, row):
            raise ValueError("Registro de QA local sem prova válida.")
