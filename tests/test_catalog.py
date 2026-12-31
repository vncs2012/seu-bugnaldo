import copy
import hashlib
import json
import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from bugnaldo import catalog


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.lab = Path(tmp)
        self.destination = self.lab / "catalogo"
        self.team = {
            "project": "abcdef123456",
            "project_data": "Dados privados que não pertencem ao perfil.",
            "roles": [
                {
                    "id": "testes",
                    "agent": "bugnaldo-abcdef123456-testes",
                    "origin": "generated",
                    "mission": 'Verifique "pedidos" com rigor 🔎.',
                    "capabilities": ["testes"],
                    "instructions": ["Registre falhas.\nInclua evidências."],
                },
                {"id": "backend", "agent": "local-backend", "origin": "existing"},
                {"id": "revisao", "agent": "local-revisao", "origin": "missing"},
            ],
        }
        self.project = self.team["project"]
        self.profile = self.destination / "agents/bugnaldo-abcdef123456-testes.toml"
        self.skill = self.destination / "skills/seu-bugnaldo-publico/SKILL.md"
        self.manifest = self.destination / ".seu-bugnaldo-publico.json"
        fixture = self.lab / "pacote"
        (fixture / "skill/references").mkdir(parents=True)
        (fixture / "skill/SKILL.md").write_text("---\nname: seu-bugnaldo-publico\n---\n")
        (fixture / "skill/references/interview.md").write_text("Entrevista de exemplo.\n")
        (fixture / "skill/references/run.md").write_text("Execução de exemplo.\n")
        (fixture / "skill/references/batch.md").write_text("Lotes de exemplo.\n")
        (fixture / "skill/references/integration.md").write_text("Integração de exemplo.\n")
        (fixture / "skill/references/delivery.md").write_text("Entrega de exemplo.\n")
        (fixture / "skill/references/models.md").write_text("Modelos de exemplo.\n")
        (fixture / "skill/references/queue.md").write_text("Fila pronta.\n")
        self.enterContext(patch.object(catalog, "__file__", str(fixture / "catalog.py")))

    def test_preview_install_idempotence_and_revert(self):
        preview = catalog.preview(self.destination, self.team)
        self.assertFalse(self.destination.exists())
        self.assertEqual(preview, catalog.apply(self.destination, self.team))
        self.assertEqual(preview["project"], self.project)
        self.assertEqual({item["action"] for item in preview["files"]}, {"create"})
        self.assertEqual({path.name for path in self.profile.parent.iterdir()}, {self.profile.name})
        self.assertEqual(self.profile.stat().st_mode & 0o777, 0o600)
        agent = tomllib.loads(self.profile.read_text())
        self.assertEqual(set(agent), {"name", "description", "developer_instructions"})
        self.assertEqual(agent["name"], self.profile.stem)
        self.assertEqual(agent["description"], self.team["roles"][0]["mission"])
        self.assertIn("Inclua evidências.", agent["developer_instructions"])
        self.assertNotIn("Dados privados", self.profile.read_text())
        self.assertTrue(self.skill.is_file())
        self.assertTrue((self.skill.parent / "references/interview.md").is_file())
        old_stat = self.profile.stat()
        result = catalog.apply(self.destination, self.team)
        self.assertEqual({item["action"] for item in result["files"]}, {"unchanged"})
        self.assertEqual(self.profile.stat().st_ino, old_stat.st_ino)
        self.assertEqual(self.profile.stat().st_mtime_ns, old_stat.st_mtime_ns)
        result = catalog.revert(self.destination, self.project)
        self.assertEqual({item["action"] for item in result["files"]}, {"remove"})
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertEqual(catalog.revert(self.destination, self.project), {"project": None, "files": []})

    def test_upgrades_catalog_from_01_without_overwriting_other_agents(self):
        with patch.object(catalog, "_SKILL_FILES", catalog._BASE_SKILL_FILES):
            catalog.apply(self.destination, self.team)
        guide = self.skill.parent / "references/run.md"
        self.assertFalse(guide.exists())
        self.assertIn(
            {"path": "skills/seu-bugnaldo-publico/references/run.md", "action": "create"},
            catalog.preview(self.destination, self.team)["files"],
        )
        catalog.apply(self.destination, self.team)
        self.assertTrue(guide.is_file())
        catalog.revert(self.destination, self.project)
        self.assertFalse(guide.exists())

    def test_adds_the_batch_guide_to_a_03_catalog_without_changing_agents(self):
        with patch.object(catalog, "_SKILL_FILES", (*catalog._BASE_SKILL_FILES, "references/run.md")):
            catalog.apply(self.destination, self.team)
        prior = self.profile.read_bytes()
        guide = self.skill.parent / "references/batch.md"
        self.assertFalse(guide.exists())
        catalog.apply(self.destination, self.team)
        self.assertTrue(guide.is_file())
        self.assertEqual(self.profile.read_bytes(), prior)
        catalog.revert(self.destination, self.project)
        self.assertFalse(guide.exists())

    def test_upgrades_from_batch_catalog_and_preserves_profiles(self):
        with patch.object(catalog, "_SKILL_FILES", catalog._SKILL_FILES[:-4]):
            catalog.apply(self.destination, self.team)
        profile = self.profile.read_bytes()
        guide = self.skill.parent / "references/integration.md"
        self.assertFalse(guide.exists())
        catalog.apply(self.destination, self.team)
        self.assertEqual(self.profile.read_bytes(), profile)
        self.assertTrue(guide.exists())
        catalog.revert(self.destination, self.project)
        self.assertFalse(guide.exists())

    def test_adds_delivery_guide_to_05_without_changing_agents(self):
        with patch.object(catalog, "_SKILL_FILES", catalog._SKILL_FILES[:-3]):
            catalog.apply(self.destination, self.team)
        before = self.profile.read_bytes()
        guide = self.skill.parent / "references/delivery.md"
        self.assertFalse(guide.exists())
        catalog.apply(self.destination, self.team)
        self.assertEqual(before, self.profile.read_bytes())
        self.assertTrue(guide.is_file())
        catalog.revert(self.destination, self.project)
        self.assertFalse(guide.exists())

    def test_adds_policy_guide_to_06_and_preserves_the_existing_agent(self):
        with patch.object(catalog, "_SKILL_FILES", catalog._SKILL_FILES[:-2]):
            catalog.apply(self.destination, self.team)
        before = self.profile.read_bytes()
        guide = self.skill.parent / "references/models.md"
        self.assertFalse(guide.exists())
        catalog.apply(self.destination, self.team)
        self.assertEqual(before, self.profile.read_bytes())
        self.assertTrue(guide.exists())
        catalog.revert(self.destination, self.project)
        self.assertFalse(guide.exists())

    def test_queue_guide_upgrades_previous_catalog_and_preserves_profiles(self):
        with patch.object(catalog, "_SKILL_FILES", catalog._SKILL_FILES[:-1]):
            catalog.apply(self.destination, self.team)
        guide = self.skill.parent / "references/queue.md"
        self.assertFalse(guide.exists())
        original = self.profile.read_bytes()
        catalog.apply(self.destination, self.team)
        self.assertTrue(guide.read_text().startswith("Fila pronta."))
        self.assertEqual(original, self.profile.read_bytes())
        catalog.revert(self.destination, self.project)
        self.assertFalse(guide.exists())

    def test_updates_and_removes_only_owned_files(self):
        foreign = self.profile.parent / "local-backend.toml"
        self.destination.mkdir(mode=0o700)
        foreign.parent.mkdir(mode=0o700)
        foreign.write_text("perfil anterior")
        catalog.apply(self.destination, self.team)
        changed_team = copy.deepcopy(self.team)
        changed_team["roles"][0]["mission"] = "Valide os fluxos de cancelamento."
        preview = catalog.preview(self.destination, changed_team)
        self.assertIn({"path": f"agents/{self.profile.name}", "action": "update"}, preview["files"])
        self.assertNotIn("cancelamento", self.profile.read_text())
        self.assertEqual(preview, catalog.apply(self.destination, changed_team))
        self.assertIn("cancelamento", self.profile.read_text())
        changed_team["roles"].pop(0)
        result = catalog.apply(self.destination, changed_team)
        self.assertIn({"path": f"agents/{self.profile.name}", "action": "remove"}, result["files"])
        self.assertFalse(self.profile.exists())
        catalog.revert(self.destination, self.project)
        self.assertEqual(foreign.read_text(), "perfil anterior")

    def test_collision_preserves_existing_files_before_any_writes(self):
        self.destination.mkdir(mode=0o700)
        self.profile.parent.mkdir(mode=0o700)
        self.profile.write_text("perfil de outro autor")
        snapshot = self.profile.read_bytes()
        for operation in (catalog.preview, catalog.apply):
            with self.assertRaisesRegex(ValueError, "Colisão"):
                operation(self.destination, self.team)
        self.assertEqual(self.profile.read_bytes(), snapshot)
        self.assertFalse(self.skill.exists())
        self.assertFalse(self.manifest.exists())

    def test_manual_edit_prevents_update_and_revert(self):
        catalog.apply(self.destination, self.team)
        previous_manifest = self.manifest.read_bytes()
        self.profile.write_text("edição local")
        with self.assertRaisesRegex(ValueError, "alterado fora"):
            catalog.apply(self.destination, self.team)
        with self.assertRaisesRegex(ValueError, "alterado fora"):
            catalog.revert(self.destination, self.project)
        self.assertEqual(self.profile.read_text(), "edição local")
        self.assertEqual(self.manifest.read_bytes(), previous_manifest)
        self.assertTrue(self.skill.exists())

    def test_different_project_cannot_take_over_installed_catalog(self):
        catalog.apply(self.destination, self.team)
        other = {"project": "123456abcdef", "roles": []}
        with self.assertRaisesRegex(ValueError, "outro projeto"):
            catalog.apply(self.destination, other)
        self.assertTrue(self.profile.exists())

    def test_rejects_symlinks_before_mutation(self):
        outside = self.lab / "fora"
        outside.mkdir()
        self.destination.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            catalog.apply(self.destination, self.team)
        self.destination.unlink()
        self.destination.mkdir(mode=0o700)
        (self.destination / "agents").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            catalog.apply(self.destination, self.team)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertFalse(self.manifest.exists())

    def test_ignores_foreign_symlink_target_and_refuses_managed_hardlink(self):
        outside = self.lab / "externo"
        outside.write_text("arquivo fora do catálogo")
        self.destination.mkdir(mode=0o700)
        self.profile.parent.mkdir(mode=0o700)
        self.profile.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "Colisão"):
            catalog.apply(self.destination, self.team)
        self.assertEqual(outside.read_text(), "arquivo fora do catálogo")
        self.profile.unlink()
        catalog.apply(self.destination, self.team)
        alias = self.lab / "alias"
        alias.hardlink_to(self.profile)
        with self.assertRaisesRegex(ValueError, "links adicionais"):
            catalog.revert(self.destination, self.project)
        self.assertEqual(alias.read_bytes(), self.profile.read_bytes())

    def test_refuses_unsafe_permissions_and_active_locations(self):
        self.destination.mkdir()
        self.destination.chmod(0o777)
        with self.assertRaisesRegex(ValueError, "permissões|gravação"):
            catalog.apply(self.destination, self.team)
        with patch.dict(os.environ, {"HOME": str(self.lab), "CODEX_HOME": str(self.destination)}):
            for path in (
                self.lab,
                self.lab / ".codex",
                self.lab / ".agents/skills",
                self.destination,
                self.destination / "subdiretorio",
                Path("/"),
            ):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    catalog.preview(path, self.team)

    def test_secret_path_and_invalid_agent_name_are_rejected(self):
        for text in ("Use /dados/confidenciais.", "OPENAI_API_KEY = ficticio", "Use ../arquivo."):
            bad = copy.deepcopy(self.team)
            bad["roles"][0]["instructions"] = [text]
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "caminhos"):
                catalog.apply(self.destination, bad)
        bad = copy.deepcopy(self.team)
        bad["roles"][0]["agent"] = "../invasor"
        with self.assertRaisesRegex(ValueError, "Nome de agente"):
            catalog.apply(self.destination, bad)
        self.assertFalse(self.destination.exists())

    def test_manifest_cannot_target_an_unmanaged_path(self):
        catalog.apply(self.destination, self.team)
        data = json.loads(self.manifest.read_text())
        data["files"]["../../../fora"] = "a" * 64
        self.manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "arquivos inválidos"):
            catalog.revert(self.destination, self.project)
        self.assertTrue(self.profile.exists())

    def test_manifest_cannot_adopt_foreign_profile_with_matching_name(self):
        catalog.apply(self.destination, self.team)
        foreign = self.profile.parent / f"bugnaldo-{self.project}-externo.toml"
        foreign.write_text('name = "bugnaldo-abcdef123456-externo"\n')
        foreign.chmod(0o600)
        data = json.loads(self.manifest.read_text())
        digest = hashlib.sha256(foreign.read_bytes()).hexdigest()
        data["files"][f"agents/{foreign.name}"] = digest
        self.manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "alterado fora"):
            catalog.revert(self.destination, self.project)
        self.assertTrue(foreign.is_file())
        self.assertTrue(self.profile.is_file())

    def test_apply_rolls_back_a_partial_install(self):
        publish = catalog._publish

        def fail_when_writing_skill(root, path, before, after):
            if path.endswith("/SKILL.md"):
                raise OSError("falha simulada")
            publish(root, path, before, after)

        with patch.object(catalog, "_publish", side_effect=fail_when_writing_skill):
            with self.assertRaisesRegex(OSError, "falha simulada"):
                catalog.apply(self.destination, self.team)
        self.assertEqual(list(self.destination.iterdir()), [])
        catalog.apply(self.destination, self.team)
        self.assertTrue(self.profile.is_file())

    def test_catalog_outside_temporary_area_must_be_empty_or_managed(self):
        self.destination.mkdir(mode=0o700)
        note = self.destination / "nota.txt"
        note.write_text("recurso existente")
        with patch.object(catalog, "_isolated", return_value=(self.destination, False)):
            with self.assertRaisesRegex(ValueError, "vazio ou já gerenciado"):
                catalog.apply(self.destination, self.team)
            self.assertEqual(note.read_text(), "recurso existente")
            note.unlink()
            catalog.apply(self.destination, self.team)
            self.assertTrue(self.profile.exists())
            note.write_text("novo recurso particular")
            catalog.apply(self.destination, self.team)
            catalog.revert(self.destination, self.project)
            self.assertEqual(note.read_text(), "novo recurso particular")


if __name__ == "__main__":
    unittest.main()
