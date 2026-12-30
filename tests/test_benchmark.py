from unittest import TestCase
from bugnaldo.benchmark import compare


class BenchmarkTests(TestCase):
    def setUp(self):
        def sample(n):
            return dict(
                id=str(n), calls=n, input_tokens=n * 10, output_tokens=3, cached_input_tokens=0, passed=True
            )

        self.data = dict(
            task="teste",
            model="local",
            rounds=[
                dict(baseline=sample(5), candidate=sample(2)),
                dict(baseline=sample(3), candidate=sample(4)),
            ],
        )

    def test_paired(self):
        metrics = compare(self.data)["metrics"]
        self.assertEqual(metrics["calls"]["saved_pct"], 25)
        self.assertEqual(metrics["total"]["median_saved"], 10)
        self.assertEqual(metrics["total"]["wins"], 1)
        self.assertIsNone(metrics["cached"]["saved_pct"])

    def test_incomplete(self):
        for key, value in (
            ("passed", False),
            ("id", "5"),
            ("calls", True),
            ("cached_input_tokens", 51),
            ("output_tokens", None),
        ):
            row = self.data["rounds"][0]["candidate"]
            old = row[key]
            row[key] = value
            with self.assertRaises(ValueError):
                compare(self.data)
            row[key] = old
        self.data["rounds"].pop()
        with self.assertRaises(ValueError):
            compare(self.data)
