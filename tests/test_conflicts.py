"""Validação, conflitos e disponibilidade de tarefas em lotes sintéticos."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from bugnaldo.conflicts import analyze, ready, validate


def task(task_id="t1", **fields):
    return {"id": task_id, "task": "Conferir a loja", "accept": ["Regra conferida"], **fields}


class ConflictTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(TemporaryDirectory()))

    def batch(self, *tasks):
        return validate(self.repo, {"tasks": list(tasks)})

    def test_normalizes_manifest_in_order_and_fills_defaults(self):
        manifest = (
            task("primeira", task="  Conferir entrada  ", depends_on=["segunda"], reads=["z.py", "a.py"]),
            task("segunda", scope=["nova.py"], risk="low"),
        )
        self.assertEqual(
            self.batch(*manifest),
            [
                {
                    "id": "primeira",
                    "task": "Conferir entrada",
                    "accept": ["Regra conferida"],
                    "scope": [],
                    "reads": ["a.py", "z.py"],
                    "depends_on": ["segunda"],
                    "risk": "auto",
                },
                {
                    "id": "segunda",
                    "task": "Conferir a loja",
                    "accept": ["Regra conferida"],
                    "scope": ["nova.py"],
                    "reads": [],
                    "depends_on": [],
                    "risk": "low",
                },
            ],
        )
        self.assertEqual(manifest[0]["task"], "  Conferir entrada  ")

    def test_rejects_unknown_fields_and_invalid_inputs(self):
        invalid = [
            None,
            {},
            {"tasks": []},
            {"tasks": {}},
            {"tasks": [task(f"t{i}") for i in range(13)]},
            {"tasks": [task(), task()]},
            {"tasks": [task()], "extra": 1},
            {"tasks": [task(reeds=["loja.py"])]},
            {"tasks": [task("1t")]},
            {"tasks": [task("T1")]},
            {"tasks": [task("a" * 33)]},
            {"tasks": [task("t1\n")]},
            {"tasks": [task(task="redação\nsegunda linha")]},
            {"tasks": [task(task="token=fixture")]},
            {"tasks": [task(accept=[])]},
            {"tasks": [task(accept=["critério", " critério "])]},
            {"tasks": [task(risk="medium")]},
            {"tasks": [task(depends_on="t2")]},
            {"tasks": [task(depends_on=["t2", "t2"]), task("t2")]},
            {"tasks": [task(depends_on=["ausente"])]},
            {"tasks": [task(depends_on=["t1"])]},
            {"tasks": [task(depends_on=["t2"]), task("t2", depends_on=["t1"])]},
        ]
        for manifest in invalid:
            with self.subTest(manifest=manifest), self.assertRaises(ValueError):
                validate(self.repo, manifest)
        self.assertEqual(len(self.batch(*(task(f"t{i}") for i in range(12)))), 12)

    def test_rejects_paths_in_both_access_modes(self):
        (self.repo / "docs").mkdir()
        (self.repo / "alias.py").symlink_to("docs")
        (self.repo / "loop.py").symlink_to("loop.py")
        for field in ("reads", "scope"):
            for paths in (
                "loja.py",
                [42],
                ["../fora.py"],
                [".env"],
                ["dados/*"],
                ["a.py", "a.py"],
                ["docs"],
                ["alias.py"],
                ["loop.py"],
            ):
                with self.subTest(field=field, paths=paths), self.assertRaises(ValueError):
                    self.batch(task(**{field: paths}))

    def test_exact_and_ancestor_conflicts_even_with_control_dependencies(self):
        tasks = self.batch(
            task("writer", scope=["docs", "same.py"], reads=["service"]),
            task(
                "dependent",
                scope=["docs/guia.md", "same.py", "service/api.py"],
                reads=["docs/install.md"],
                depends_on=["writer"],
            ),
            task("reader", reads=["service"]),
            task("free", scope=["docs-extra/guia.md", "same.py.bak"]),
        )
        conflicts = analyze(tasks)
        self.assertEqual(
            conflicts,
            [
                {
                    "kind": "write_write",
                    "tasks": ["writer", "dependent"],
                    "paths": ["docs", "docs/guia.md", "same.py"],
                },
                {
                    "kind": "write_read",
                    "tasks": ["writer", "dependent"],
                    "paths": ["docs", "docs/install.md", "service", "service/api.py"],
                },
                {
                    "kind": "write_read",
                    "tasks": ["dependent", "reader"],
                    "paths": ["service", "service/api.py"],
                },
            ],
        )
        self.assertEqual(ready(tasks, {entry["id"]: "pending" for entry in tasks}, conflicts, 4), ["free"])

    def test_observed_changes_report_scope_escapes_and_actual_collisions(self):
        tasks = self.batch(
            task("first", scope=["principal.py"], reads=["lib/utils.py"]),
            task("second", scope=["extra.py"]),
            task("third", reads=["dados"]),
        )
        observed = {
            "first": ["principal.py", "extra.py", "dados/catalogo.py"],
            "second": ["lib", "dados/catalogo.py", "principal.py/other"],
        }
        self.assertEqual(
            analyze(tasks, observed),
            [
                {"kind": "out_of_scope", "tasks": ["first"], "paths": ["dados/catalogo.py", "extra.py"]},
                {
                    "kind": "out_of_scope",
                    "tasks": ["second"],
                    "paths": ["dados/catalogo.py", "lib", "principal.py/other"],
                },
                {
                    "kind": "write_write",
                    "tasks": ["first", "second"],
                    "paths": ["dados/catalogo.py", "extra.py", "principal.py", "principal.py/other"],
                },
                {"kind": "write_read", "tasks": ["first", "second"], "paths": ["lib", "lib/utils.py"]},
                {"kind": "write_read", "tasks": ["first", "third"], "paths": ["dados", "dados/catalogo.py"]},
                {"kind": "write_read", "tasks": ["second", "third"], "paths": ["dados", "dados/catalogo.py"]},
            ],
        )

    def test_read_only_tasks_may_share_reads_but_any_write_is_outside_scope(self):
        tasks = self.batch(task("first", reads=["lib.py"]), task("second", reads=["lib.py"]))
        self.assertEqual(analyze(tasks), [])
        self.assertEqual(
            analyze(tasks, {"first": ["lib.py"]}),
            [
                {"kind": "out_of_scope", "tasks": ["first"], "paths": ["lib.py"]},
                {"kind": "write_read", "tasks": ["first", "second"], "paths": ["lib.py"]},
            ],
        )

    def test_ready_preserves_manifest_order_and_subtracts_running_tasks(self):
        tasks = self.batch(
            task("later", depends_on=["earlier"]), task("earlier"), task("other"), task("last")
        )
        states = {"later": "pending", "earlier": "running", "other": "pending", "last": "pending"}
        self.assertEqual(ready(tasks, states, [], 1), [])
        self.assertEqual(ready(tasks, states, [], 2), ["other"])
        self.assertEqual(ready(tasks, states, [], 3), ["other", "last"])
        states["earlier"] = "reported"
        self.assertEqual(ready(tasks, states, [], 2), ["later", "other"])
        for status in ("pending", "running", "blocked", "stale"):
            states["earlier"] = status
            with self.subTest(status=status):
                self.assertNotIn("later", ready(tasks, states, [], 4))

    def test_reported_dependencies_with_conflicts_do_not_release_dependents(self):
        tasks = self.batch(
            task("upstream"),
            task("middle", depends_on=["upstream"]),
            task("downstream", depends_on=["middle"]),
            task("free"),
        )
        conflicts = analyze(tasks, {"upstream": ["fora.py"]})
        states = {"upstream": "reported", "middle": "reported", "downstream": "pending", "free": "pending"}
        self.assertEqual(ready(tasks, states, conflicts, 4), ["free"])


if __name__ == "__main__":
    unittest.main()
