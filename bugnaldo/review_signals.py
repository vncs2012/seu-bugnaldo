"""Turn tester evidence into a bounded, non-approving review recommendation."""

from __future__ import annotations

_DEPTH = {"focused": 0, "standard": 1, "deep": 2}
_MODE_DEPTH = {"economic": "focused", "balanced": "standard", "rigorous": "deep"}
_COUNT_FIELDS = ("total", "passed", "failed", "skipped")
_SIDE_STATUSES = {"passed", "failed"}
_COMMAND_STATUSES = {"passed", "failed", "timeout", "error"}
_DIFFERENCE_STATUSES = {"unchanged", "fixed", "regression", "changed", "inconclusive"}


def _counts(value: object, *, signed: bool = False) -> dict | None:
    if not isinstance(value, dict):
        return None
    result = {}
    for field in _COUNT_FIELDS:
        count = value.get(field)
        result[field] = count if type(count) is int and (signed or count >= 0) else None
    return result


def _valid_status(value: object, allowed: set[str]) -> bool:
    return isinstance(value, str) and value in allowed


def _raise_depth(current: str, requested: object) -> str:
    if not isinstance(requested, str) or requested not in _DEPTH:
        return current
    return requested if _DEPTH[requested] > _DEPTH[current] else current


def signals(checks: dict | None, review: dict | None, mode: str) -> dict:
    """Summarize evidence anomalies and suggest review effort and next action.

    The returned action is guidance only. It never approves a candidate or
    changes an integration gate, and it deliberately excludes test output.
    """
    reasons: list[str] = []

    def add(reason: str) -> None:
        if reason not in reasons:
            reasons.append(reason)

    def inspect_delta(delta: dict | None) -> None:
        if delta is None:
            return
        if delta["failed"] is not None and delta["failed"] > 0:
            add("test_regression")
        if delta["passed"] is not None and delta["passed"] < 0:
            add("pass_count_down")
        if delta["total"] is not None and delta["total"] < 0:
            add("test_coverage_down")
        if delta["skipped"] is not None and delta["skipped"] > 0:
            add("skip_count_up")

    if isinstance(mode, str) and mode in _MODE_DEPTH:
        depth = _MODE_DEPTH[mode]
    else:
        depth = "deep"
        add("invalid_mode")

    if not isinstance(review, dict):
        add("review_missing")
    else:
        if review.get("coverage_complete") is not True:
            if type(review.get("scope_gaps")) is int and review["scope_gaps"] > 0:
                add("uncovered_changes")
            else:
                add("review_incomplete")
        if review.get("checks_reusable") is not True and checks is not None:
            add("checks_not_reusable")
        depth = _raise_depth(depth, review.get("depth"))

    if checks is None:
        add("checks_missing")
    elif not isinstance(checks, dict):
        add("checks_invalid")
    else:
        base = checks.get("base")
        candidate = checks.get("candidate")
        differences = checks.get("differences")

        if not isinstance(base, dict) or not _valid_status(base.get("status"), _SIDE_STATUSES):
            add("base_invalid")
        if not isinstance(candidate, dict):
            add("candidate_missing")
        elif candidate.get("status") == "failed":
            add("candidate_failed")
        elif candidate.get("status") != "passed":
            add("candidate_inconclusive")

        for side in (base, candidate):
            counts = _counts(side.get("counts")) if isinstance(side, dict) else None
            if (
                not counts
                or None in counts.values()
                or counts["total"] == 0
                or (counts["total"] != counts["passed"] + counts["failed"] + counts["skipped"])
            ):
                add("check_evidence_incomplete")
            elif counts["skipped"]:
                add("checks_skipped")
            elif side is candidate and (counts["failed"] or not counts["passed"]):
                add("candidate_inconclusive")

        check_status = checks.get("status")
        if check_status != "passed":
            if check_status == "failed" and "candidate_failed" not in reasons:
                add("checks_failed")
            elif check_status == "error":
                add("checks_error")
            else:
                add("checks_inconclusive")

        if not isinstance(differences, dict):
            add("check_evidence_incomplete")
        else:
            base_commands = base.get("commands") if isinstance(base, dict) else None
            candidate_commands = candidate.get("commands") if isinstance(candidate, dict) else None
            difference_commands = differences.get("commands")
            valid_command_arrays = (
                isinstance(base_commands, list)
                and bool(base_commands)
                and isinstance(candidate_commands, list)
                and isinstance(difference_commands, list)
                and len(base_commands) == len(candidate_commands) == len(difference_commands)
            )
            if not valid_command_arrays:
                add("check_evidence_incomplete")
            else:
                if any(
                    not isinstance(item, dict) or not _valid_status(item.get("status"), _COMMAND_STATUSES)
                    for item in base_commands + candidate_commands
                ):
                    add("check_evidence_incomplete")
                if any(
                    not (
                        isinstance(item, str)
                        and _valid_status(item, _DIFFERENCE_STATUSES)
                        or isinstance(item, dict)
                        and _valid_status(item.get("status"), _DIFFERENCE_STATUSES)
                    )
                    for item in difference_commands
                ):
                    add("check_evidence_incomplete")

                for side, allowed in ((base_commands, _SIDE_STATUSES), (candidate_commands, {"passed"})):
                    if any(
                        not isinstance(item, dict) or not _valid_status(item.get("status"), allowed)
                        for item in side
                    ):
                        add("check_evidence_incomplete")
            if (
                not _valid_status(differences.get("status"), _DIFFERENCE_STATUSES)
                or differences.get("status") == "inconclusive"
            ):
                add("check_evidence_incomplete")
            if differences.get("status") == "regression":
                add("test_regression")

            if isinstance(difference_commands, list):
                for item in difference_commands:
                    if isinstance(item, str) and item == "regression":
                        add("test_regression")
                    elif isinstance(item, dict):
                        if item.get("status") == "regression":
                            add("test_regression")
                        inspect_delta(_counts(item.get("counts"), signed=True))

            delta = _counts(differences.get("counts"), signed=True)
            if delta is None:
                base_counts = _counts(base.get("counts")) if isinstance(base, dict) else None
                candidate_counts = _counts(candidate.get("counts")) if isinstance(candidate, dict) else None
                if base_counts is not None and candidate_counts is not None:
                    delta = {
                        key: None
                        if base_counts[key] is None or candidate_counts[key] is None
                        else candidate_counts[key] - base_counts[key]
                        for key in _COUNT_FIELDS
                    }
            inspect_delta(delta)

    # Any evidence anomaly calls for a deeper look. A count regression and a
    # failing candidate need rework; missing or invalid evidence needs inquiry.
    anomalous = bool(reasons)
    if anomalous:
        depth = "deep"
    serious = {"candidate_failed", "checks_failed", "test_regression"}
    if serious.intersection(reasons):
        action = "rework"
    elif anomalous:
        action = "investigate"
    else:
        action = "review"

    reusable = (
        not anomalous
        and isinstance(checks, dict)
        and checks.get("status") == "passed"
        and isinstance(review, dict)
        and review.get("coverage_complete") is True
        and review.get("checks_reusable") is True
    )
    return {"depth": depth, "reuse": reusable, "reasons": reasons, "action": action}
