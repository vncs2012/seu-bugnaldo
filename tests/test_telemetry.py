import io
import json
import unittest

from bugnaldo.telemetry import parse_events, validate_usage


def completed(usage):
    return json.dumps({"type": "turn.completed", "usage": usage}).encode("utf-8")


class TelemetryTest(unittest.TestCase):
    def test_sums_completed_turns_and_retains_subset_counters(self):
        first = dict(input_tokens=100, cached_input_tokens=80, output_tokens=9, reasoning_output_tokens=3)
        second = dict(input_tokens=30, cached_input_tokens=20, output_tokens=15, reasoning_output_tokens=0)
        events = b"\n".join(
            (
                b'{"type":"turn.started","usage":{"input_tokens":50}}',
                completed(first),
                b'{"type":"item.completed","usage":{"output_tokens":50}}',
                completed(second),
            )
        )
        self.assertEqual(
            parse_events(io.BytesIO(events)),
            dict(input_tokens=130, cached_input_tokens=100, output_tokens=24, reasoning_output_tokens=3),
        )

    def test_excludes_counts_missing_in_any_completed_turn(self):
        partial = dict(input_tokens=7, cached_input_tokens=4)
        events = b"\n".join((completed(partial), completed(dict(input_tokens=5, output_tokens=0))))
        self.assertEqual(parse_events(io.BytesIO(events)), {"input_tokens": 12})
        self.assertIsNone(parse_events(io.BytesIO(events + b'\n{"type":"turn.completed"}')))

    def test_zero_is_a_measurement(self):
        self.assertEqual(parse_events(io.BytesIO(completed({"output_tokens": 0}))), {"output_tokens": 0})

    def test_rejects_untrusted_values_without_discarding_valid_counters(self):
        self.assertEqual(
            validate_usage(
                dict(
                    input_tokens=4,
                    cached_input_tokens=5,
                    output_tokens=0,
                    reasoning_output_tokens=True,
                    private="dado sintético",
                )
            ),
            dict(input_tokens=4, output_tokens=0),
        )
        self.assertIsNone(
            validate_usage(
                dict(
                    input_tokens=-1,
                    cached_input_tokens=1.0,
                    output_tokens="7",
                    reasoning_output_tokens=1 << 63,
                )
            )
        )

    def test_excludes_a_count_if_its_sum_overflows(self):
        events = b"\n".join(
            (
                completed(dict(input_tokens=(1 << 63) - 1, output_tokens=1)),
                completed(dict(input_tokens=1, output_tokens=2)),
            )
        )
        self.assertEqual(parse_events(io.BytesIO(events)), {"output_tokens": 3})

    def test_ignores_invalid_or_oversized_lines_and_resumes_at_next_event(self):
        events = b"\n".join(
            (
                b'{"type":"turn.completed","usage":{"input_tokens":20,"input_tokens":30}}',
                b'{"type":"turn.completed","usage":[],"type":"error"}',
                b"\xff",
                b"[" * 2048 + b"]" * 2048,
                b" " * (256 * 1024) + completed({"input_tokens": 20}),
                completed({"input_tokens": 15}),
            )
        )
        self.assertEqual(parse_events(io.BytesIO(events)), {"input_tokens": 15})

    def test_fails_closed_without_a_completed_measurement(self):
        events = b'{"type":"item.completed","item":{"text":"texto restrito"}}\n{"usage":{}}\n'
        self.assertIsNone(parse_events(io.BytesIO(events)))
