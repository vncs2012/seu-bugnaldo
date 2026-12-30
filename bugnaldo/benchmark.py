"""Comparação offline de rodadas pareadas com aceite externo comum."""

from pathlib import Path
from statistics import median

from .telemetry import validate_usage
from .usage import input_path
from .workspace import clean, read_json


def add_parser(actions, command):
    p = command(actions, "benchmark", "Comparar contadores de rodadas validadas sem chamar IA")
    p.add_argument("--pairs", type=Path, required=True, help="arquivo JSON com rodadas pareadas")


def _measure(data, seen):
    if not isinstance(data, dict) or data.get("passed") is not True:
        raise ValueError("Exija aprovação independente dos dois resultados antes de comparar.")
    identity = clean(data.get("id"))
    if identity in seen:
        raise ValueError("Não repita a mesma execução.")
    seen.add(identity)
    counts = validate_usage(data)
    calls = data.get("calls")
    if not counts or not {"input_tokens", "cached_input_tokens", "output_tokens"} <= counts.keys():
        raise ValueError("Informe entrada, cache e saída válidos em cada rodada.")
    if type(calls) is not int or not 1 <= calls <= 10**9:
        raise ValueError("Informe a quantidade de chamadas ao modelo.")
    total = counts["input_tokens"] + counts["output_tokens"]
    return dict(
        calls=calls,
        total=total,
        cached=counts["cached_input_tokens"],
        uncached_input=counts["input_tokens"] - counts["cached_input_tokens"],
        output=counts["output_tokens"],
    )


def compare(data):
    rows = data.get("rounds")
    if not isinstance(rows, list) or not 2 <= len(rows) <= 500:
        raise ValueError("Use de 2 a 500 rodadas pareadas.")
    task = clean(data.get("task"))
    model = clean(data.get("model"))
    seen = set()
    pairs = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"baseline", "candidate"}:
            raise ValueError("Cada rodada requer baseline e candidate.")
        pairs.append({key: _measure(value, seen) for key, value in row.items()})
    metrics = {}
    for field in pairs[0]["baseline"]:
        baseline = sum(pair["baseline"][field] for pair in pairs)
        candidate = sum(pair["candidate"][field] for pair in pairs)
        diffs = [pair["baseline"][field] - pair["candidate"][field] for pair in pairs]
        metrics[field] = dict(
            baseline=baseline,
            candidate=candidate,
            saved=baseline - candidate,
            saved_pct=round(100 * (baseline - candidate) / baseline, 2) if baseline else None,
            median_saved=median(diffs),
            wins=sum(x > 0 for x in diffs),
        )
    return dict(task=task, model=model, rounds=len(rows), metrics=metrics)


def run(a, repo, home):
    return compare(read_json(input_path(a.pairs, repo, home)))


def human(data):
    print(data["rounds"], "rodadas ·", data["model"], "· base → candidato · economia")
    for field, label in (
        ("calls", "Chamadas"),
        ("total", "Tokens"),
        ("cached", "Cache"),
        ("uncached_input", "Entrada sem cache"),
        ("output", "Saída"),
    ):
        row = data["metrics"][field]
        pct = row["saved_pct"]
        print(
            label, row["baseline"], "→", row["candidate"], "·", f"{pct}%" if pct is not None else "sem base"
        )
