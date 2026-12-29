import unittest

from utils.jogo.leitura_feiticos import ler_mecanicas
from utils.jogo.sugestao_defesas import (
    REGRAS,
    REGRAS_AVADA,
    analisar_ataque,
    eh_hostil,
    grau_do_feitico,
    sugerir_defesas,
)

DEFESAS = [*REGRAS, *REGRAS_AVADA]


def sugestoes(nome, pasta, grau, descricao, propriedades=None, **perfil):
    ataque = analisar_ataque(nome, pasta, grau, descricao, perfil)
    return {
        item.nome: item.certa
        for item in sugerir_defesas(ataque, [*DEFESAS, *(propriedades or {})], propriedades)
    }


class SugestaoDefesasTests(unittest.TestCase):
    def test_grau_aceita_os_dois_jeitos_de_escrever(self) -> None:
        for texto, grau in (("Básico Ⅰ", 1), ("Intermediário IV", 4), ("Avançado Ⅶ", 7), ("Especial", 0)):
            self.assertEqual(grau_do_feitico(texto), grau)

    def test_so_ataque_recebe_sugestao(self) -> None:
        self.assertTrue(eh_hostil({"tipos": ["Debuff"]}, "Encantamentos"))
        self.assertTrue(eh_hostil({"tipos": ["Invocação"]}, "Trevas/Necromancia"))
        self.assertTrue(eh_hostil({"tipos": ["Transformação"], "respostas": ["Fortitude"]}))
        self.assertFalse(eh_hostil({"tipos": ["Cura"], "respostas": ["Contra-feitiço"]}))
        self.assertFalse(eh_hostil({"tipos": ["Proteção", "Dano"]}, "DCAT"))
        self.assertFalse(eh_hostil(
            {"tipos": ["Utilidade"], "respostas": ["Percepção"], "quem_reage": "Quem observa o alvo"}
        ))

    def test_fragilis_depende_da_mira(self) -> None:
        texto = "Enfraquece temporariamente a resistência física do alvo."
        contato = sugestoes(
            "Fragilis", "Encantamentos", "Básico Ⅰ", texto, tipos=["Debuff"], mira="Contato"
        )
        self.assertEqual(
            {nome for nome, certa in contato.items() if certa},
            {"Deffensio", "Repellium", "Expecto Slave"},
        )
        lampejo = sugestoes(
            "Fragilis", "Encantamentos", "Básico Ⅰ", texto, tipos=["Debuff"], mira="Lampejo"
        )
        self.assertTrue(lampejo["Fianto Duri"])
        self.assertTrue(lampejo["Salvio Hexia"])
        # O Protego só segura a categoria Duelos, mesmo contra um lampejo.
        self.assertNotIn("Protego", lampejo)

    def test_cada_defesa_especializada_so_aparece_contra_o_que_segura(self) -> None:
        for defesa, dados in (
            ("Aequora Teggo", ("Incendio", "Duelos", "Intermediário Ⅴ", "Um jato de chamas.")),
            ("Protego Circeu", ("Pullus", "Transfiguração", "Básico Ⅱ", "Transforma em galinha.")),
            ("Repello", ("Incarcerous", "DCAT", "Intermediário Ⅳ", "Conjura cordas mágicas.")),
            ("Protego Horribilis", ("Mentis Mortis", "Trevas/Maldições", "Avançado VII", "Mata.")),
            ("Anima Praesidium", ("Imperio", "Trevas", "Avançado VII", "Assume controle total.")),
        ):
            with self.subTest(defesa=defesa):
                self.assertTrue(sugestoes(*dados, tipos=["Controle"]).get(defesa))
                comum = sugestoes("X", "Duelos", "Intermediário Ⅲ", "Empurra.", tipos=["Dano"])
                self.assertNotIn(defesa, comum)

    def test_palavra_fora_de_contexto_nao_engana(self) -> None:
        for texto, defesa in (
            ("Serve para cortar cordas.", "Repello"),
            ("Cria correntes de ar.", "Repello"),
            ("Queima sem produzir chamas.", "Aequora Teggo"),
            ("Controle total sobre as raízes.", "Anima Praesidium"),
        ):
            with self.subTest(texto=texto):
                achadas = sugestoes("X", "Duelos", "Intermediário Ⅲ", texto, tipos=["Dano"])
                self.assertNotIn(defesa, achadas)
        dominio = sugestoes("Imperio", "Trevas", "VII", "A vítima é dominada.", tipos=["Controle"])
        self.assertTrue(dominio["Anima Praesidium"])

    def test_feitico_contra_criaturas_so_traz_talvez(self) -> None:
        achadas = sugestoes("Arania Exumai", "DCAT", "Básico Ⅰ", "Aranhas.", tipos=["Dano"])
        self.assertTrue(achadas)
        self.assertFalse(any(achadas.values()))

    def test_pv_de_animal_nao_vira_protecao(self) -> None:
        self.assertEqual(ler_mecanicas("Conjura um lobo.\n**PV: 4.**")[0]["tipos"], [])
        self.assertEqual(ler_mecanicas("Ergue um escudo.\n**PV: 4.**")[0]["tipos"], ["Proteção"])

    def test_salvio_hexia_so_segura_lampejos_ate_o_proprio_grau(self) -> None:
        for grau, mira, segura in (
            ("Básico Ⅰ", "Lampejo", True),
            ("Intermediário Ⅴ", "Lampejo", True),
            ("Avançado Ⅵ", "Lampejo", False),
            ("Básico Ⅰ", "Contato", False),
            ("Básico Ⅰ", "", False),
        ):
            for escrito in (None, {"Salvio Hexia": ["Lampejos"]}):
                with self.subTest(grau=grau, mira=mira, escrito=escrito):
                    achadas = sugestoes(
                        "X", "Duelos", grau, "Empurra.", escrito, tipos=["Dano"], mira=mira
                    )
                    self.assertEqual(achadas.get("Salvio Hexia", False), segura)

    def test_impacto_e_so_dano_concussivo(self) -> None:
        concussivo = {"inicial": "1d6+3", "tipo_inicial": "concussivo"}
        for texto, dano, segura in (
            ("Empurra.", concussivo, True),
            ("**1d6+3 de dano concussivo.**", {}, True),
            ("Empurra.", {"inicial": "1d6+3", "tipo_inicial": "ígneo"}, False),
            ("Tira a resistência a dano concussivo.", {}, False),
            ("Enfraquece o alvo.", {}, False),
        ):
            with self.subTest(texto=texto, dano=dano):
                achadas = sugestoes(
                    "X", "Encantamentos", "Básico Ⅰ", texto, tipos=["Dano"], mira="Lampejo", dano=dano
                )
                for defesa in ("Specullum", "Repellere Basiorum"):
                    self.assertEqual(achadas.get(defesa, False), segura)
        uso = [{"nome": "Vivos", "cd": "", "texto": "Causa 1d6 de dano concussivo."}]
        for perfil in (
            {"usos": uso},
            {"dano": {"inicial": "", "sustentado": "+2", "tipo_sustentado": "concussivo"}},
        ):
            with self.subTest(perfil=perfil):
                self.assertTrue(sugestoes(
                    "X", "Duelos", "Básico Ⅰ", "Empurra.", tipos=["Dano"], mira="Lampejo", **perfil
                )["Specullum"])
        azaracao = sugestoes(
            "X", "Encantamentos", "Básico Ⅰ", "Uma azaração.", tipos=["Debuff"], mira="Lampejo"
        )
        self.assertTrue(azaracao["Repellere Basiorum"])
        self.assertNotIn("Specullum", azaracao)

    def test_o_que_foi_escrito_na_revisao_respeita_os_limites(self) -> None:
        for pasta, segura in (("Duelos", True), ("Encantamentos", False)):
            with self.subTest(pasta=pasta):
                achadas = sugestoes(
                    "X", pasta, "Básico Ⅰ", "Empurra.", {"Protego": ["Lampejos"]},
                    tipos=["Dano"], mira="Lampejo",
                )
                self.assertEqual(achadas.get("Protego", False), segura)
        for escrito, segura in (("Feitiços corpóreos", True), ("Feitiços incorpóreos", False)):
            with self.subTest(escrito=escrito):
                achadas = sugestoes(
                    "Incarcerous", "DCAT", "Intermediário Ⅳ", "Conjura cordas mágicas.",
                    {"Escudo Novo": [escrito]}, tipos=["Controle"],
                )
                self.assertEqual(achadas.get("Escudo Novo", False), segura)

    def test_avada_so_aceita_as_defesas_que_a_citam(self) -> None:
        achadas = sugestoes(
            "Avada Kedavra", "Trevas/Maldições/Imperdoáveis", "Avançado VII", "Morte instantânea.",
            {"Escudo Novo": ["lampejos"]}, tipos=["Dano"], mira="Lampejo",
        )
        self.assertEqual(
            achadas, {"Vital Reflectus": True, "Hiciello": True}
        )

    def test_defesa_nova_entra_pelo_que_foi_escrito_na_revisao(self) -> None:
        achadas = sugestoes(
            "Raio", "Duelos", "Intermediário Ⅲ", "Um raio.", {"Escudo Novo": ["Lampejos"]},
            tipos=["Dano"], mira="Lampejo",
        )
        self.assertTrue(achadas["Escudo Novo"])


if __name__ == "__main__":
    unittest.main()
