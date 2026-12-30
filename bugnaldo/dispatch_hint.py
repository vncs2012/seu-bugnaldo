"""Small, non-authoritative coordinator hints for a fast-flow result."""

from __future__ import annotations


_MODES = {"economic", "balanced", "rigorous"}
_DEPTH = {
    "economic": "targeted",
    "balanced": "as_needed",
    "rigorous": "deep",
}
_ACCESS = {"read-only", "scoped-edit"}


def _valid_reservation(value: object) -> bool:
    """Recognize the internal fast-flow reservation without exposing its contents."""
    if not isinstance(value, dict):
        return False
    ticket = value.get("ticket")
    packet = value.get("packet")
    if not isinstance(ticket, str) or not ticket.strip() or not isinstance(packet, dict):
        return False
    if not all(isinstance(packet.get(key), str) and packet[key] for key in ("id", "role", "revision")):
        return False
    access = packet.get("code_access")
    if not isinstance(access, str) or access not in _ACCESS or not isinstance(packet.get("scope"), list):
        return False
    context = packet.get("context")
    return (
        isinstance(context, dict)
        and context.get("code_access") == access
        and isinstance(context.get("acceptance"), list)
    )


def _review(mode: str) -> dict:
    return {
        "tests": "counts_only",
        "diff": "summary_only",
        "reuse": "same_revision_only",
        "anomalies": "inspect",
        "depth": _DEPTH[mode],
        "qa": "independent",
        "approve": False,
    }


def hint(result: object, mode: str) -> dict:
    """Return a tiny decision hint, never a verdict or a copy of private state.

    A complete reservation takes precedence over ``next.action == "wait"``:
    fast-flow reports the post-reservation state, so the packet still needs to
    be sent. The hint only points at the existing packet and preserves its
    access and acceptance constraints; it does not return the packet or ticket.
    """
    if not isinstance(result, dict) or not isinstance(mode, str) or mode not in _MODES:
        return {"action": "stop", "reason": "invalid_input"}

    next_state = result.get("next")
    next_action = next_state.get("action") if isinstance(next_state, dict) else None

    if result.get("reservation_error"):
        action = "stop"
    elif next_action in ("failure", "budget", "stale"):
        action = "stop"
    elif isinstance(next_state, dict) and next_state.get("status") in ("halted", "stale"):
        action = "stop"
    elif _valid_reservation(result.get("reservation")):
        action = "delegate"
    elif next_action == "dispatch":
        action = "reserve"
    elif next_action in ("review", "batch_review"):
        action = "review"
    elif next_action == "wait":
        action = "wait"
    else:
        action = "stop"

    decision = {"action": action, "approve": False}
    if action == "stop":
        decision["reason"] = (
            "reservation_error"
            if result.get("reservation_error")
            else (next_action if next_action in ("budget", "failure", "stale") else "blocked")
        )
    if action == "review":
        decision["review"] = _review(mode)
    if action == "delegate":
        packet = result["reservation"]["packet"]
        context = packet["context"]
        decision.update(access="packet_only", criteria="preserve")
        if packet["code_access"] == "read-only":
            review = context.get("review", {})
            signal = review.get("signal")
            if signal:
                decision["review"] = signal
                checks = context.get("checks")
                if checks:
                    decision["tests"] = {side: checks[side]["counts"] for side in ("base", "candidate")}
            else:
                decision["review"] = _review(mode)
    return decision
