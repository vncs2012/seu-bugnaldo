"""Amostras por fonte para estimativas a partir do histórico v1."""

import json
import tempfile
import unittest
from pathlib import Path

from bugnaldo import learning
from bugnaldo.revision import digest, team_identity


def observation(**fields):
    return {
        "agent": "dev-a",
        "role": "dev",
        "model": "medio",
        "risk": "normal",
        "passed": 1,
        "failed": 0,
        "reworked": 0,
        "measured": 1,
        "tokens": 100,
        **fields,
    }


class ForecastHistoryTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(root) / "historico-v1.json"
        self.team = {"project": str(Path(root) / "checkout"), "agents": ["dev-a"], "model_policy": "antiga"}
        self.models = [{"id": "medio"}, {"id": "forte"}]

    def history(self, *sources):
        data = {
            "type": "bugnaldo-learning-v1",
            "project": self.team["project"],
            "team": team_identity(self.team),
            "sources": {f"{index:032x}": rows for index, rows in enumerate(sources, start=1)},
        }
        self.path.write_text(json.dumps(dict(data, digest=digest(data))), encoding="utf-8")

    def load(self):
        return learning.load(self.path, self.team, self.models)

    def test_percentil_usa_uma_media_por_fonte_com_tentativas_medidas(self):
        repeated = observation(passed=2, tokens=20)
        self.history(
            [observation(tokens=0)],
            [observation(tokens=10)],
            [observation(passed=2, measured=2, tokens=41)],
            [repeated, repeated, observation(passed=0, reworked=1, tokens=52)],
            [observation(passed=0, failed=1, tokens=20_000)],
            [observation(passed=5, measured=0, tokens=0)],
        )

        self.assertEqual(
            self.load(),
            [
                observation(
                    passed=13,
                    failed=1,
                    reworked=1,
                    measured=8,
                    tokens=20_143,
                    measured_sources=5,
                    p80=31,
                )
            ],
        )

    def test_percentil_arredonda_o_rank_para_cima_sem_interpolar(self):
        self.history(*([observation(tokens=tokens)] for tokens in (50, 20, 40, 10, 1000, 30)))

        self.assertEqual(self.load()[0]["p80"], 50)

    def test_fontes_distintas_com_a_mesma_media_e_arredondamento_exato(self):
        base = 2**80
        measured = observation(passed=3, measured=3, tokens=3 * base + 1)
        self.history([measured], [measured])

        self.assertEqual(
            self.load(),
            [observation(passed=6, measured=6, tokens=6 * base + 2, measured_sources=2, p80=base + 1)],
        )

    def test_separa_agente_papel_modelo_risco_e_omite_modelos_fora_do_catalogo(self):
        items = [
            observation(tokens=55),
            observation(agent="dev-b", tokens=0),
            observation(role="tester", tokens=72),
            observation(model="forte", tokens=91),
            observation(risk="high", tokens=37),
            observation(risk="low", measured=0, tokens=0),
        ]
        self.history(
            [*items, observation(model="removido", tokens=20_000)],
            [observation(passed=0, failed=1, measured=0, tokens=0)],
        )
        key_fields = ("agent", "role", "model", "risk")

        expected = [dict(item, measured_sources=item["measured"], p80=item["tokens"]) for item in items]
        expected[0]["failed"] = 1
        self.assertEqual(self.load(), sorted(expected, key=lambda row: tuple(row[key] for key in key_fields)))

    def test_historico_legado_permanece_intacto_e_acompanha_a_troca_da_politica_de_modelos(self):
        row = observation(passed=6, measured=2, tokens=101)
        self.history([row])
        before = self.path.read_bytes()
        changed_policy = dict(self.team, model_policy="nova")

        loaded = learning.load(self.path, changed_policy, self.models)

        self.assertEqual(loaded, [dict(row, measured_sources=1, p80=51)])
        self.assertEqual(self.path.read_bytes(), before)

    def test_rejeita_outro_checkout_ou_equipe_e_digest_alterado(self):
        self.history([observation()])
        for team in (
            dict(self.team, project="/outro/checkout"),
            dict(self.team, agents=["dev-b"]),
        ):
            with self.subTest(team=team):
                with self.assertRaisesRegex(ValueError, "Histórico alterado"):
                    learning.load(self.path, team, self.models)

        content = json.loads(self.path.read_text(encoding="utf-8"))
        content["sources"][f"{1:032x}"][0]["tokens"] += 1
        self.path.write_text(json.dumps(content), encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "Histórico alterado"):
            self.load()

    def test_valida_linhas_de_modelos_fora_do_catalogo(self):
        self.history([observation()], [observation(model="removido", measured=0)])

        with self.assertRaisesRegex(ValueError, "Histórico de desempenho inválido"):
            self.load()
