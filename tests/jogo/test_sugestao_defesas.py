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
            {"Deffensio", "Repellium", "Salvio Hexia", "Expecto Slave"},
        )
        lampejo = sugestoes(
            "Fragilis", "Encantamentos", "Básico Ⅰ", texto, tipos=["Debuff"], mira="Lampejo"
        )
        self.assertTrue(lampejo["Fianto Duri"])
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

    def test_salvio_hexia_vai_ate_o_proprio_grau(self) -> None:
        for grau, segura in (("Básico Ⅰ", True), ("Intermediário Ⅴ", True), ("Avançado Ⅵ", False)):
            with self.subTest(grau=grau):
                achadas = sugestoes("X", "Duelos", grau, "Empurra.", tipos=["Dano"])
                self.assertEqual(achadas.get("Salvio Hexia", False), segura)
        cordas = sugestoes(
            "Incarcerous", "DCAT", "Intermediário Ⅳ", "Conjura cordas mágicas.", tipos=["Controle"]
        )
        self.assertNotIn("Salvio Hexia", cordas)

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
