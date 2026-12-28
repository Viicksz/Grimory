from __future__ import annotations

import unittest

from utils.jogo.feiticos_combate import limpar_mecanicas_legadas, linhas_do_feitico
from utils.jogo.leitura_feiticos import ler_mecanicas, sugerir_opcoes


class LeituraFeiticosTests(unittest.TestCase):
    """Os textos são regras reais das fichas da biblioteca."""

    def ler(self, *regras: str):
        return ler_mecanicas("Texto narrativo.\n" + "\n".join(f"**{regra}**" for regra in regras))

    def test_sugestoes_vem_do_que_esta_escrito(self) -> None:
        sugestoes = sugerir_opcoes(
            "Conjura um lampejo que vira um escudo.\n**PV: 4**\n**Duração de 1d4+2 rodadas**"
        )
        self.assertEqual(
            {menu: list(opcoes) for menu, opcoes in sugestoes.items()},
            {
                "mira": ["Lampejo"], "respostas": ["Esquiva"], "tipos": ["Proteção"],
                "unidade": ["Rodada"], "encerramento": ["Proteção com PV"],
            },
        )
        self.assertEqual(sugerir_opcoes("Um feitiço sem regras escritas."), {})

    def test_dano_inicial_e_continuo(self) -> None:
        perfil, _ = self.ler("1d4+2 de dano elétrico, +2 de dano elétrico por turno sustentado.")
        self.assertEqual(perfil["tipos"], ["Dano"])
        self.assertEqual(perfil["dano"]["inicial"], "1d4+2")
        self.assertEqual(perfil["dano"]["tipo_inicial"], "elétrico")
        self.assertEqual(perfil["dano"]["sustentado"], "+2")

    def test_dano_de_um_tipo_le_o_tipo(self) -> None:
        for texto, tipo in (
            ("**2d8+4 de dano de sufocamento.**", "sufocamento"),
            ("**2d8+4 de dano ígneo.**", "ígneo"),
            ("**2d8+4 de dano ao alvo.**", ""),
        ):
            with self.subTest(texto=texto):
                self.assertEqual(ler_mecanicas(texto)[0]["dano"].get("tipo_inicial", ""), tipo)

    def test_cura_imediata_e_por_rodada(self) -> None:
        perfil, _ = self.ler("2d6+med de cura intantaneamente e 1d4+1 por rodada durante 2 rodadas.")
        self.assertEqual(perfil["cura"]["formula"], "2d6+med de cura")
        self.assertEqual((perfil["cura"]["continua"], perfil["cura"]["rodadas"]), ("1d4+1", "2"))
        self.assertEqual(perfil["duracao"]["unidade"], "")
        linhas = linhas_do_feitico(perfil)
        self.assertIn(("Cura", "2d6+med de cura"), linhas)
        self.assertIn(("Cura contínua", "1d4+1 por rodada, durante 2 rodadas"), linhas)

    def test_barreira_com_pv_duracao_e_reacao(self) -> None:
        perfil, _ = self.ler(
            "Durante 1d4+2 rodadas ou até se quebrar.",
            "PV: 4.",
            "Protege contra feitiços elementares de fogo.",
            "Quando conjurado como reação a CD aumenta em +4.",
        )
        self.assertEqual(perfil["tipos"], ["Proteção"])
        self.assertEqual(perfil["protecao"]["pv"], "4")
        self.assertEqual(perfil["duracao"]["valor"], "1d4+2")
        self.assertEqual(perfil["duracao"]["unidade"], "Rodada")
        self.assertEqual(perfil["defesa"]["momento"], "Ambas")
        self.assertEqual(perfil["defesa"]["ajuste_cd_reacao"], 4)

    def test_condicao_com_teste_do_alvo(self) -> None:
        perfil, _ = self.ler(
            "O alvo deve realizar um teste de Fortitude para tentar resistir ao feitiço; "
            "em caso de falha, fica inconsciente por 2 turnos."
        )
        self.assertEqual(perfil["respostas"], ["Fortitude"])
        self.assertEqual(perfil["efeito_combate"]["condicao"], "Inconsciente")
        self.assertEqual(perfil["duracao"]["valor"], "2")
        self.assertEqual(perfil["quem_reage"], "O alvo")

    def test_percepcao_e_teste_de_quem_observa(self) -> None:
        perfil, _ = self.ler("Exige teste de percepção contra CD: 16 + Aptidão do conjurador")
        self.assertEqual(perfil["quem_reage"], "Quem observa o alvo")
        self.assertEqual(perfil["respostas"], ["Percepção"])

    def test_teste_do_conjurador_nao_vira_reacao_do_alvo(self) -> None:
        perfil, _ = self.ler("O conjurador deve realizar um teste de Fortitude para resistir ao impacto.")
        self.assertEqual(perfil["respostas"], [])

    def test_tabela_de_danos_fica_para_quem_revisa(self) -> None:
        perfil, achados = self.ler(
            "Objetos pequenos causam 1d6 de dano concussivo.",
            "Objetos médios causam 2d6 de dano concussivo.",
        )
        self.assertEqual(perfil["dano"]["inicial"], "")
        self.assertEqual(achados, [])

    def test_limpeza_nao_apaga_linha_que_explica_um_teste(self) -> None:
        regra = "**O alvo deve realizar um teste de Reflexo, mas ainda recebe 1d4+3 de dano concussivo.**"
        self.assertEqual(limpar_mecanicas_legadas(regra), regra)
        self.assertEqual(limpar_mecanicas_legadas("**5d6 de dano ígneo.**"), "")
        for frase in (
            "**Quando conjurado como reação a CD aumenta em +4.**",
            "**Quando lançado contra roupas, causa 1d4+2 de dano ao portador.**",
            "**CD Base: Objetos pequenos causam 1d6 de dano concussivo.**",
        ):
            self.assertEqual(limpar_mecanicas_legadas(frase), frase)


if __name__ == "__main__":
    unittest.main()
