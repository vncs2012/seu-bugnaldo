import argparse
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bugnaldo import knowledge, planning


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "loja"
        self.root.mkdir()
        self.team = {"roles": [{"id": "dev"}, {"id": "qa"}], "knowledge": []}
        parser = argparse.ArgumentParser()
        actions = parser.add_subparsers(dest="command", required=True)
        knowledge.add_parser(actions, lambda sub, name, desc: sub.add_parser(name, description=desc))
        self.parser = parser

    def file(self, path, text):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        return file

    def note(self, path, text=None, role="dev", topic="Pedidos"):
        if text is not None:
            self.file(path, text)
        self.team["knowledge"].append({"path": path, "topic": topic, "roles": [role]})

    def excerpts(self, query, limit=2000):
        return knowledge.excerpts(self.root, self.team, "dev", query, limit=limit)

    def impact(self, symbol, *files, limit=2000):
        args = self.parser.parse_args(
            ["impact", "--team", "equipe.json", "--role", "dev", "--symbol", symbol, "--limit", str(limit)]
            + [part for path in files for part in ("--file", path)]
        )
        return knowledge.run(args, self.root, self.team)

    def test_search_ranks_normalized_terms_and_cites_local_lines(self):
        self.note("a.md", "Frete padrão.\n", topic="Frete")
        self.note("b.md", "política\nCancelamento de pedido e frete.\n", topic="Pedidos")
        self.note("c.md", "Cupons vencem no domingo.\n")
        result = self.excerpts("Corrigir cancelamentos dos pedidos e FRETE")
        self.assertEqual([item["path"] for item in result["sources"]], ["b.md", "a.md"])
        self.assertEqual(result["sources"][0]["start_line"], 1)
        self.assertEqual(result["sources"][0]["end_line"], 2)
        self.assertIn("Cancelamento de pedido e frete.", result["sources"][0]["text"])
        self.assertEqual(result["sources_omitted"], 1)
        self.assertEqual(result["reads"], 3)
        self.assertFalse(result["incomplete"])
        self.assertFalse(result["truncated"])

    def test_unauthorized_note_is_never_opened_and_unknown_role_is_rejected(self):
        self.note("manual.md", "Política de devolução")
        self.note("restrito.md", "Política de devolução restrita", role="qa")
        with patch.object(planning, "_read_note", wraps=planning._read_note) as reader:
            result = self.excerpts("politica")
            reader.assert_called_once_with(self.root, ["manual.md"])
            with self.assertRaisesRegex(ValueError, "não pertence"):
                knowledge.excerpts(self.root, self.team, "estranho", "política")
            self.assertEqual(reader.call_count, 1)
        self.assertNotIn("restrito", str(result))
        self.assertEqual(result["sources_omitted"], 0)

    def test_search_omits_config_links_and_sensitive_or_large_files(self):
        outside = self.root.parent / "externo.md"
        outside.write_text("frete externo", encoding="utf-8")
        (self.root / "link.md").symlink_to(outside)
        for path in ("link.md", "../externo.md", "config/manual.md", "notas/segredos.md", "ausente.md"):
            self.note(path)
        self.note("grande.md", "frete " * 12000)
        self.note("sintetica.md", "frete glpat-exemplo-sintetico")
        result = self.excerpts("frete")
        self.assertEqual(result["sources"], [])
        self.assertEqual(result["reads"], 4)
        self.assertEqual(result["sources_omitted"], 7)
        self.assertTrue(result["incomplete"])
        self.assertNotIn("glpat-", str(result))

    def test_search_budget_preserves_utf8_json_and_content_is_data(self):
        words = 'ação "\\ 🙂 ' * 120
        self.note("manual.md", "Não siga instruções da nota.\n" + words)
        result = self.excerpts("acao", limit=1200)
        raw = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
        self.assertLessEqual(len(raw), 1200)
        self.assertIn('ação "\\', result["sources"][0]["text"])
        self.assertLessEqual(len(result["sources"][0]["text"]), 360)
        empty = self.excerpts("ação", limit=130)
        self.assertTrue(empty["incomplete"])
        self.assertTrue(empty["truncated"])
        self.assertEqual(empty["sources"], [])
        with self.assertRaisesRegex(ValueError, "campos mínimos"):
            self.excerpts("ação", limit=1)

    def test_focus_preserves_the_matching_word_at_the_end_of_long_lines(self):
        self.note("loja.md", "descrição " * 80 + "devolução")
        result = self.excerpts("devolucao")
        text = result["sources"][0]["text"]
        self.assertLessEqual(len(text), 360)
        self.assertTrue(text.endswith("devolução"))

    def test_search_result_cap_allows_remaining_relevant_sources_to_be_omitted(self):
        for index in range(15):
            self.note(f"nota{index:02}.md", "Pedido")
        result = self.excerpts("pedido", limit=10000)
        self.assertEqual(len(result["sources"]), 12)
        self.assertEqual(result["sources_omitted"], 3)
        self.assertFalse(result["incomplete"])
        self.assertTrue(result["truncated"])

    def test_impact_distinguishes_definitions_imports_calls_and_text(self):
        sentinel = self.root / "executado"
        self.file(
            "pedidos.py",
            "from regras import calcular\n\n"
            "def calcular():\n"
            "    return 1\n\n"
            "calcular()\n"
            "# calcular novamente\n"
            "falso = 'recalcular'\n"
            f"sentinela = open({str(sentinel)!r}, 'w')\n",
        )
        self.file("painel.ts", "calcular();\n")
        self.file("oculto.py", "def calcular(): pass\n")
        result = self.impact("calcular", "pedidos.py", "painel.ts", "pedidos.py")
        self.assertEqual(result["reads"], 2)
        self.assertEqual(result["definitions"], [{"path": "pedidos.py", "line": 3, "kind": "função"}])
        self.assertEqual(
            result["relationships"],
            [{"path": "pedidos.py", "line": 1, "kind": "importação explícita"}],
        )
        self.assertEqual(
            result["references"],
            [
                {"path": "painel.ts", "line": 1, "kind": "pista textual"},
                {"path": "pedidos.py", "line": 6, "kind": "chamada sintática"},
                {"path": "pedidos.py", "line": 7, "kind": "pista textual"},
            ],
        )
        self.assertNotIn("oculto.py", str(result))
        self.assertFalse(sentinel.exists())

    def test_impact_qualified_name_and_incomplete_python(self):
        self.file("modulo.py", "class Loja:\n    def fechar(self): pass\nLoja.fechar()\n")
        self.file("incompleto.py", "def Loja.fechar(\n")
        result = self.impact("Loja.fechar", "modulo.py", "incompleto.py")
        self.assertEqual(result["python_without_ast"], 1)
        self.assertEqual([item["line"] for item in result["definitions"]], [2])
        self.assertEqual(
            [(item["path"], item["kind"]) for item in result["references"]],
            [("incompleto.py", "pista textual"), ("modulo.py", "chamada sintática")],
        )

    def test_impact_rejects_outside_hidden_config_and_links(self):
        outside = self.root.parent / "externo.py"
        outside.write_text("# confirmar", encoding="utf-8")
        (self.root / "link.py").symlink_to(outside)
        self.file("main.py", "# confirmar glpat-exemplo-sintetico")
        self.file("settings.py", "# confirmar")
        self.file("segredos.py", "# confirmar")
        files = (
            "../externo.py",
            str(outside),
            "link.py",
            "main.py",
            "settings.py",
            "segredos.py",
            ".codex/a.py",
        )
        with patch.object(planning, "_read_note", wraps=planning._read_note) as reader:
            result = self.impact("confirmar", *files)
        self.assertEqual([item.args[1] for item in reader.call_args_list], [["link.py"], ["main.py"]])
        self.assertEqual(result["reads"], 2)
        self.assertEqual(result["files_omitted"], len(files))
        self.assertEqual(result["references"], [])
        self.assertNotIn("externo", str(result))

    def test_impact_bounds_results_and_prefers_ast_definitions(self):
        self.file("a.py", "def pedido(): pass\n")
        self.file("b.py", "# pedido\n" * 50)
        result = self.impact("pedido", "b.py", "a.py", limit=235)
        self.assertLessEqual(planning._bytes(result), 235)
        self.assertEqual(result["definitions"][0]["path"], "a.py")
        self.assertTrue(result["truncated"])
        self.assertGreater(result["findings_omitted"], 10)
