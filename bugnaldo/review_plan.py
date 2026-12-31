"""Plano compacto para orientar a revisão independente de um candidato."""

from __future__ import annotations

from pathlib import Path
from subprocess import TimeoutExpired

from . import evidence

_RISK = {"low": 0, "normal": 1, "medium": 1, "high": 2, "critical": 2}
_DEPTH = ("focused", "standard", "deep")
_MAX_PATH_LENGTH = 500
_MAX_GIT_OUTPUT = 128 * 1024


class _GitUnavailable(Exception):
    pass


def _git(repo: Path, git: list[str], args: list[str]) -> bytes:
    try:
        code, output, truncated = evidence._capture(
            [*git, *args], repo, evidence._GIT_ENV, 10, limit=_MAX_GIT_OUTPUT
        )
    except (OSError, RuntimeError, ValueError, TimeoutError):
        raise _GitUnavailable from None
    if code != 0 or truncated:
        raise _GitUnavailable
    return output


def _path_text(raw: bytes) -> str | None:
    try:
        name = raw.decode("utf-8")
    except UnicodeError:
        return None
    parts = name.split("/")
    if (
        not name
        or len(name) > _MAX_PATH_LENGTH
        or not name.isprintable()
        or name.startswith("/")
        or "\\" in name
        or any(part in {"", ".", ".."} for part in parts)
    ):
        return None
    return name


def _scope_paths(scope: list[str]) -> tuple[list[str], bool]:
    if not isinstance(scope, list):
        return [], False
    paths = set()
    valid = True
    for name in scope:
        if (
            not isinstance(name, str)
            or not name
            or len(name) > _MAX_PATH_LENGTH
            or not name.isprintable()
            or name.startswith("/")
            or "\\" in name
            or any(part in {"", ".", ".."} for part in name.split("/"))
        ):
            valid = False
            continue
        paths.add(name)
    return sorted(paths), valid


def _numstat(raw: bytes) -> tuple[set[bytes], int, int, set[bytes]]:
    paths = set()
    binary = set()
    added = removed = 0
    for record in raw.split(b"\0"):
        if not record:
            continue
        fields = record.split(b"\t", 2)
        if len(fields) != 3:
            raise _GitUnavailable
        added_text, removed_text, path = fields
        if not path:
            raise _GitUnavailable
        paths.add(path)
        if added_text.isdigit() and removed_text.isdigit():
            added += int(added_text)
            removed += int(removed_text)
        else:
            binary.add(path)
    return paths, added, removed, binary


def _complexity(file_count: int, added: int, removed: int, unknown_count: int) -> int:
    churn = added + removed
    if file_count >= 12 or churn >= 1000:
        return 2
    if file_count >= 5 or churn >= 250 or unknown_count:
        return 1
    return 0


def review_plan(
    repo: Path, scope: list[str], risk: str, checks: dict | None = None, *, project_skill: bool = False
) -> dict:
    """Build a review plan from all tracked and untracked changes relative to HEAD.

    ``checks['status'] == 'passed'`` means the caller already validated a
    successful candidate run against its comparison baseline. The result only
    guides review effort; it does not approve the candidate or modify any gate.
    """
    scoped, scope_valid = _scope_paths(scope)
    risk_name = risk.strip().lower() if isinstance(risk, str) else ""
    risk_valid = risk_name in _RISK
    risk_level = _RISK.get(risk_name, 2)
    failure = None
    raw_paths: set[bytes] = set()
    added = removed = 0
    unknown_raw: set[bytes] = set()
    diff_check = None

    try:
        root = Path(repo).expanduser().resolve(strict=True)
        if not root.is_dir():
            raise _GitUnavailable
        git = evidence._git_options(root)
        tracked_raw, added, removed, binary_raw = _numstat(
            _git(
                root,
                git,
                ["diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--numstat", "-z", "HEAD", "--"],
            )
        )
        untracked_output = _git(root, git, ["ls-files", "--others", "--exclude-standard", "-z"])
        untracked_raw = {item for item in untracked_output.split(b"\0") if item}
        if project_skill and untracked_raw:
            from .catalog import current_skill_paths

            # O snapshot já protege alterações externas. Nunca retire um diff rastreado.
            untracked_raw -= current_skill_paths(root)
        raw_paths = tracked_raw | untracked_raw
        unknown_raw = binary_raw | untracked_raw
        if checks is not None:
            # Nunca exponha linhas do diff ou nomes fora do escopo ao destinatário.
            diff_check = evidence._execute(
                [*git, "diff", "--no-ext-diff", "--no-textconv", "--check", "HEAD", "--"],
                root, evidence._GIT_ENV, 10, diff_check=True,
            )["status"]
    except (OSError, RuntimeError, ValueError, TimeoutExpired, _GitUnavailable):
        failure = "git_diff_unavailable"

    shown_paths = {}
    unresolved = 0
    for raw in sorted(raw_paths):
        display = _path_text(raw)
        if display is None:
            unresolved += 1
        else:
            shown_paths[raw] = display

    changed = set(shown_paths.values())
    unknown_count = len(unknown_raw)
    complexity_level = _complexity(len(raw_paths), added, removed, unknown_count)
    if failure:
        complexity_level = 2
    passed = isinstance(checks, dict) and checks.get("status") == "passed"
    if not risk_valid or not scope_valid or unresolved:
        effective_level = 2
    else:
        effective_level = max(risk_level, complexity_level)

    # Paths outside the caller-provided scope stay private; expose only counts.
    gaps = sum(path not in scoped for path in changed) + unresolved
    review_paths = sorted(set(scoped) & changed)
    coverage_complete = (
        failure is None and unresolved == 0 and scope_valid and gaps == 0 and not unknown_count
    )
    reusable = passed and coverage_complete and diff_check == "passed"
    if not reusable:
        effective_level = 2

    recommendations = ["review_every_changed_path", "request_only_relevant_excerpts_if_needed"]
    if gaps:
        recommendations.append("authorize_additional_paths_for_unscoped_changes")
    if reusable:
        recommendations.append("reuse_passed_comparison_without_rerunning_checks")
    else:
        recommendations.append("resolve_missing_or_failed_check_evidence_before_relying_on_it")
    if failure:
        recommendations.append("inspect_git_state_before_narrowing_review")

    result = {
        "depth": _DEPTH[effective_level],
        "complexity": {
            "level": _DEPTH[complexity_level],
            "changed_files": len(raw_paths) if failure is None else None,
            "added_lines": added if failure is None else None,
            "removed_lines": removed if failure is None else None,
            "unknown_files": unknown_count if failure is None else None,
        },
        "review_paths": review_paths,
        "scope_gaps": gaps,
        "coverage_complete": coverage_complete,
        "checks_reusable": reusable,
        "rerun_checks": not reusable,
        "request_excerpts_on_demand": True,
        "recommendations": recommendations,
    }
    if diff_check is not None:
        result["diff_check"] = diff_check
    if not risk_valid:
        result["risk_input_valid"] = False
    if not scope_valid:
        result["scope_input_valid"] = False
    if unresolved:
        result["unresolved_paths"] = unresolved
    if failure:
        result["error"] = failure
    return result
