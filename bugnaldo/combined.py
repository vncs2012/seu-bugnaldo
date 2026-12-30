"""Revisão e combinação de uma revisão específica do lote, sem merge na origem."""

import re
import secrets
import tempfile
from pathlib import Path

from . import batch, checks, integration, review
from .revision import digest
from .run_cli import _transaction
from .workspace import read_json, write_json

_SUCCESS = {"passed", "fixed"}


def revision_id(current):
    if current.running or current.reasons or current.collisions:
        raise ValueError("Confira batch status. Há reservas em andamento, conflitos ou revisões inválidas.")
    return digest([current.index, {key: job.state for key, job in current.jobs.items()}])


def _confirmed(current, expected):
    revision = revision_id(current)
    if expected is not None and revision != expected:
        raise ValueError("O lote mudou desde a revisão solicitada. Confira batch review.")
    return revision


def _private(path, create=False):
    if path.is_symlink():
        raise ValueError("Use somente diretórios reais para as candidatas.")
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    if path.exists():
        batch.check_root(path)
    return path


class Assessment:
    """Conteúdo efêmero. O recibo grava somente identificadores e resultados estruturados."""

    def __init__(self, root, current, expected=None):
        self.revision = _confirmed(current, expected)
        self.root = root
        self.base = current.index["base"]
        self.complete = all(phase == "reported" for phase in current.statuses.values())
        self.changes = integration.collect(root, self.base, current.changed)
        self.report = review.analyze(self.changes)

    def _location(self, create=False):
        parent = _private(self.root / "candidates", create)
        return _private(parent / self.revision, create)

    def result(self):
        return {
            "revision": self.revision,
            "base": self.base,
            "verified": False,
            "reported": self.complete,
            "review": self.report,
            "eligible": self.complete and bool(self.changes) and not self.report["blocked"],
        }

    def open(self, *, required=False):
        folder = self._location()
        path = folder / "receipt.json"
        if not path.exists() and not path.is_symlink():
            if required:
                raise ValueError("Prepare a revisão atual com batch integrate antes de testar.")
            return None
        receipt = read_json(path)
        if (
            receipt.pop("digest", None) != digest(receipt)
            or receipt.get("revision") != self.revision
            or not isinstance(receipt.get("runs"), list)
            or not isinstance(receipt.get("directory"), str)
            or not re.fullmatch("[0-9a-f]{16}", receipt["directory"])
            or receipt.get("review") != digest(self.report)
        ):
            raise ValueError("O recibo não corresponde à revisão atual.")
        dest = _private(folder / receipt["directory"])
        if integration.verify(dest, self.base, self.changes) != receipt.get("fingerprint"):
            raise ValueError("O conteúdo da candidata mudou. Descarte as evidências antigas.")
        return receipt

    def _save(self, receipt, *, replace=False):
        write_json(
            self._location() / "receipt.json", dict(receipt, digest=digest(receipt)), replace_draft=replace
        )

    def create(self, repo, refresh):
        if not self.complete:
            raise ValueError("Conclua todas as etapas e confira os relatos antes de integrar.")
        if not self.changes:
            raise ValueError("O lote não tem alterações efetivas para integrar.")
        if self.report["blocked"]:
            return dict(self.result(), failed=True, status="blocked")
        receipt = self.open()
        if receipt is None:
            name = secrets.token_hex(8)
            dest = self._location(create=True) / name
            integration.materialize(repo, dest, self.base, self.changes)
            receipt = {
                "revision": self.revision,
                "directory": name,
                "fingerprint": integration.verify(dest, self.base, self.changes),
                "review": digest(self.report),
                "runs": [],
            }
            _confirmed(refresh(), self.revision)
            self._save(receipt)
        else:
            _confirmed(refresh(), self.revision)
        return dict(self.result(), status="integrated", failed=False, combined=self.summary(receipt))

    def tree(self, receipt):
        return self._location() / receipt["directory"] / "trees" / "combined"

    def summary(self, receipt):
        latest = last_runs(receipt)
        return {
            "worktree": str(self.tree(receipt)),
            "revision": self.revision,
            "attempts": len(receipt["runs"]),
            "commands": len(latest),
            "tests_passed": bool(latest) and all(r["classification"] in _SUCCESS for r in latest),
            "last_results": latest,
        }


def last_runs(receipt):
    if not receipt:
        return []
    return list({row["command_id"]: row for row in receipt["runs"]}.values())


def _compare(repo, assessment, receipt, argv, timeout, diagnose):
    # Preparar também a referência a partir do commit fixado. O checkout pessoal
    # pode conter edições locais e jamais serve de diretório de testes.
    with tempfile.TemporaryDirectory(prefix="bugnaldo-test-", dir="/tmp") as temp:
        base = integration.materialize(repo, Path(temp) / "base", assessment.base, [])
        # Reconstituir a versão conferida. A cópia de consulta fica acessível
        # ao usuário e pode ser editada enquanto a suíte estiver rodando.
        dest = Path(temp) / "candidate"
        candidate = integration.materialize(repo, dest, assessment.base, assessment.changes)
        if integration.verify(dest, assessment.base, assessment.changes) != receipt["fingerprint"]:
            raise ValueError("A cópia de teste diverge da candidata revisada.")
        results = checks.compare(base, candidate, argv, timeout)
    results.update(command_id=digest(argv), probes=[])
    if diagnose and results["classification"] == "regression":
        owners = sorted({item["task"] for item in assessment.changes})
        for owner in owners:
            partial = [item for item in assessment.changes if item["task"] != owner]
            if not partial:
                continue  # Sem a única tarefa resta a base, que já passou.
            with tempfile.TemporaryDirectory(prefix="bugnaldo-probe-", dir="/tmp") as temp:
                tree = integration.materialize(repo, Path(temp) / "probe", assessment.base, partial)
                probe = checks.run_once(tree, argv, timeout)
            results["probes"].append({"without": owner, "status": probe["status"]})
    return results


def test(a, repo, root, refresh):
    if not a.allow_exec or not 1 <= a.timeout <= 3600:
        raise ValueError("Use --allow-exec e um prazo de 1 a 3600 segundos por processo.")
    if len(a.argv) < 2 or a.argv[0] != "--" or not a.argv[1]:
        raise ValueError("Informe o comando autorizado e seus argumentos após --.")
    argv = a.argv[1:]
    with _transaction(root / batch._INDEX):
        assessment = Assessment(root, refresh(), a.expect)
        receipt = assessment.open(required=True)
        if not assessment.result()["eligible"]:
            raise ValueError("Revisão incompleta ou com bloqueios.")
    result = _compare(repo, assessment, receipt, argv, a.timeout, a.diagnose)
    with _transaction(root / batch._INDEX):
        _confirmed(refresh(), assessment.revision)
        # A conferência inclui arquivos novos, modos e índice. Rejeitar
        # resultados concorrentes que chegaram fora da ordem das provas.
        if assessment.open(required=True) != receipt:
            raise ValueError("O recibo mudou durante os testes. Confira batch status --details.")
        receipt["runs"].append(result)
        assessment._save(receipt, replace=True)
        summary = assessment.summary(receipt)
    return {
        "status": result["classification"],
        "revision": assessment.revision,
        "verified": False,
        "comparison": result,
        "tests_passed": summary["tests_passed"],
        "failed": not summary["tests_passed"],
    }


def status(root, current):
    if not (root / "candidates").is_dir() or set(current.statuses.values()) != {"reported"}:
        return None
    try:
        assessment = Assessment(root, current)
        receipt = assessment.open()
        if receipt:
            return assessment.summary(receipt)
    except (ValueError, OSError):
        return {"status": "stale", "tests_passed": False}
    return None
