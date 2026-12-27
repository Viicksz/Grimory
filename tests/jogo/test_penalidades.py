from __future__ import annotations

import unittest
from types import SimpleNamespace

from utils.jogo.combate import consumir_acao
from utils.jogo.leitura_feiticos import ler_mecanicas
from utils.jogo.penalidades import (
    impedimento,
    ler_penalidades,
    lembrete_externo,
    rolar_d20,
    situacao_da_reacao,
    situacao_do_teste,
)
from tests.jogo.test_combate import participante

ATAQUE = {"acao", "ataque"}


def afetado(texto: str = "", condicao: str = "", nome: str = "Azaração"):
    pessoa = participante("Ana", "Aliados")
    pessoa.efeitos = [
        {"id": "1", "tipo": "condicao", "nome": nome, "condicao": condicao, "texto": texto}
    ]
    return pessoa


def dados(*valores: int):
    fila = list(valores)
    return lambda _minimo, _maximo: fila.pop(0)


class LeituraPenalidadesTests(unittest.TestCase):
    """As regras são textos reais das fichas."""

    def ler(self, regra: str):
        return [(item.valor, set(item.onde)) for item in ler_penalidades(regra)]

    def test_textos_das_fichas(self) -> None:
        casos = {
            "Durante 1d4 turnos, o alvo recebe debuff de 1d4 em testes de pontaria, e ataques "
            "durante um duelo ou combate clássico": [("1d4", {"Pontaria", "ataque"})],
            "Durante 1d4 turnos, o alvo terá desvantagem em todas suas ações":
                [("desvantagem", {"acao"})],
            "o alvo sofre -5 em testes de Percepção, -5 em testes de Pontaria e -5 em jogadas de "
            "ataque": [("5", {"Percepção"}), ("5", {"Pontaria"}), ("5", {"ataque"})],
            "o alvo recebe debuff de 1d4+1 ao realizar feitiços verbais e sofre -3 em todos os "
            "testes de Reflexo": [("1d4+1", {"feitico"}), ("3", {"Reflexo"})],
            "recebem debuff de 1d4+1 em todos os testes de Fortitude e +3 de dano sempre que forem "
            "atingidos por qualquer ataque": [("1d4+1", {"Fortitude"})],
            "o alvo sofre uma penalidade de um -1d4 em todas as suas ações": [("1d4", {"acao"})],
            "sofre -6 em testes baseados em Destreza": [("6", {"Destreza", "base:Destreza"})],
        }
        for regra, esperado in casos.items():
            with self.subTest(regra=regra):
                self.assertEqual(self.ler(regra), esperado)

    def test_o_que_nao_esta_claro_fica_com_o_mestre(self) -> None:
        for regra in (
            "", "Fica desorientado.",
            "sofre uma penalidade de -1 em todas as ações de movimento. Essa penalidade aumenta em "
            "-1 ao final de cada turno, até um Teste de Fortitude",
            "A cada ação realizada, o alvo faz um teste. Em caso de falha, desvantagem em ataques",
        ):
            with self.subTest(regra=regra):
                self.assertEqual(self.ler(regra), [])

    def test_incapaz_so_quando_a_ficha_fala_em_agir(self) -> None:
        perfil, _ = ler_mecanicas(
            "**O alvo sofre um debuff de -4 em testes de vontade e se torna incapaz de sustentar "
            "feitiços**"
        )
        self.assertEqual(perfil["efeito_combate"]["condicao"], "")
        perfil, _ = ler_mecanicas("**O alvo se torna __incapaz__ de realizar qualquer ação.**")
        self.assertEqual(perfil["efeito_combate"]["condicao"], "Incapaz de agir")

    def test_duracao_em_combate_tem_prioridade(self) -> None:
        for regra, valor, unidade in (
            ("Durante 4d6 horas ou 1d4+2 turnos em combate, sofre", "1d4+2", "Turno"),
            ("Duração: 1d4 turnos.", "1d4", "Turno"),
            ("fica paralisado pelo próximo turno", "1", "Turno"),
            ("Durante 2 horas", "2", "Hora"),
        ):
            with self.subTest(regra=regra):
                duracao = ler_mecanicas(f"**{regra}**")[0]["duracao"]
                self.assertEqual((duracao["valor"], duracao["unidade"]), (valor, unidade))


class RolagemComEfeitosTests(unittest.TestCase):
    def test_sem_efeitos_nada_muda(self) -> None:
        rolagem = rolar_d20(participante("Ana", "Aliados"), 5, ATAQUE, dados(12))
        self.assertEqual((rolagem.dado, rolagem.ajuste, rolagem.detalhe), (12, 0, "d20 12 +5"))

    def test_desvantagem_fica_com_o_menor(self) -> None:
        pessoa = afetado("desvantagem em ataques")
        rolagem = rolar_d20(pessoa, 5, ATAQUE, dados(20, 4))
        self.assertEqual((rolagem.dado, rolagem.ajuste), (4, 0))
        self.assertIn("dados 20 e 4", rolagem.detalhe)

    def test_desconto_so_onde_a_regra_vale(self) -> None:
        pessoa = afetado("debuff de 1d4+1 em testes de Pontaria e ataques")
        self.assertEqual(rolar_d20(pessoa, 0, ATAQUE, dados(10, 3)).ajuste, -4)
        self.assertEqual(rolar_d20(pessoa, 0, situacao_do_teste("Pontaria"), dados(10, 1)).ajuste, -2)
        self.assertEqual(rolar_d20(pessoa, 0, situacao_do_teste("Vontade"), dados(10)).ajuste, 0)

    def test_reacoes(self) -> None:
        esquiva = situacao_da_reacao("Esquiva", "Reflexo")
        resistencia = situacao_da_reacao("Resistência — Reflexo", "Reflexo")
        for regra, na_esquiva, na_resistencia in (
            ("-2 em todas as ações", -2, 0),
            ("-3 em todos os testes de Reflexo", -3, -3),
            ("-4 em testes baseados em Destreza", -4, -4),
            ("-4 em testes de Destreza e Esquiva", -4, 0),
        ):
            with self.subTest(regra=regra):
                pessoa = afetado(regra)
                self.assertEqual(rolar_d20(pessoa, 0, esquiva, dados(9)).ajuste, na_esquiva)
                self.assertEqual(rolar_d20(pessoa, 0, resistencia, dados(9)).ajuste, na_resistencia)

    def test_quem_nao_pode_agir(self) -> None:
        for condicao in ("Incapaz de agir", "Inconsciente", "Paralisado"):
            with self.subTest(condicao=condicao):
                pessoa = afetado(condicao=condicao)
                self.assertIn(condicao, impedimento(pessoa))
                with self.assertRaisesRegex(ValueError, "não pode agir"):
                    consumir_acao(pessoa, "padrao")
                self.assertFalse(pessoa.acao_padrao_usada)
        for condicao in ("Cego", "Impedido", "Desarmado", ""):
            self.assertEqual(impedimento(afetado(condicao=condicao)), "")

    def test_rolagem_externa_so_lembra(self) -> None:
        self.assertIn("-2 por Azaração", lembrete_externo(afetado("-2 em ataques"), ATAQUE))
        self.assertEqual(lembrete_externo(SimpleNamespace(efeitos=[]), ATAQUE), "")


if __name__ == "__main__":
    unittest.main()
