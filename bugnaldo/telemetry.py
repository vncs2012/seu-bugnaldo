"""Lê somente os contadores de uso publicados pelo Codex em JSONL."""

from __future__ import annotations

import json
from typing import BinaryIO

_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
_MAX_COUNT = (1 << 63) - 1
_MAX_LINE = 64 * 1024


def validate_usage(value: object) -> dict[str, int] | None:
    """Retém somente contadores inteiros válidos, sem deduzir valores ausentes."""
    if not isinstance(value, dict):
        return None
    counts = {
        field: count
        for field in _FIELDS
        if type(count := value.get(field)) is int and 0 <= count <= _MAX_COUNT
    }
    for total, subset in (
        ("input_tokens", "cached_input_tokens"),
        ("output_tokens", "reasoning_output_tokens"),
    ):
        if total in counts and subset in counts and counts[subset] > counts[total]:
            del counts[subset]
    return counts or None


def _unique(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


class _EventUsage:
    """Acumula eventos completos com um buffer de tamanho limitado."""

    def __init__(self) -> None:
        self._line = bytearray()
        self._discard = False
        self._total: dict[str, int] | None = None

    def feed(self, chunk: bytes) -> None:
        *lines, tail = chunk.split(b"\n")
        for line in lines:
            self._append(line)
            self.finish_line()
        self._append(tail)

    def _append(self, part: bytes) -> None:
        if self._discard:
            return
        if len(self._line) + len(part) > _MAX_LINE:
            self._line.clear()
            self._discard = True
        else:
            self._line.extend(part)

    def finish_line(self) -> None:
        if self._line:
            try:
                event = json.loads(self._line.decode("utf-8"), object_pairs_hook=_unique)
            except (ValueError, RecursionError):
                event = None
            if isinstance(event, dict) and event.get("type") == "turn.completed":
                counts = validate_usage(event.get("usage")) or {}
                if self._total is None:
                    self._total = counts
                else:
                    self._total = {
                        field: total + counts[field]
                        for field, total in self._total.items()
                        if field in counts
                    }
        self._line.clear()
        self._discard = False

    @property
    def usage(self) -> dict[str, int] | None:
        return validate_usage(self._total)


def parse_events(stream: BinaryIO) -> dict[str, int] | None:
    """Soma contadores medidos em todos os turnos concluídos do fluxo."""
    events = _EventUsage()
    while chunk := stream.read(_MAX_LINE):
        events.feed(chunk)
    events.finish_line()
    return events.usage
