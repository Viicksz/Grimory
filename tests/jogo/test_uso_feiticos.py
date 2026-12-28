from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from discord.ext import commands

from comandos.biblioteca.executar import ItemIndice
from comandos.jogo.combate import (
    AlvosAreaView,
    AtaqueExternoModal,
    BarreiraAtaqueView,
    TipoAtaqueView,
    _ajuste_cd_reacao,
    _eh_defesa,
    _menus_de_reacao,
    _reacoes_ao_feitico,
    CategoriaFeiticoCombateView,
    CombateCog,
    ControleCombateView,
    ExecutarAtaqueView,
    ReacaoAtaqueView,
    SelecionarAlvoAtaqueView,
    _dano_feitico,
    embed_acoes_turno,
    embed_combate,
)
from tests.jogo.test_combate import participante
from utils.fichas.fichas import FichaPersonagem
from utils.geral.biblioteca import EntradaBiblioteca
from utils.jogo.combate import (
    EQUIPE_ALIADOS,
    EQUIPE_OPONENTES,
    aplicar_dano_combate,
    ativar_habilidade_combate,
    atingir_barreira,
    avancar_turno,
    barreiras_ativas,
    carregar_combate,
    criar_combate,
    encerrar_efeito,
    iniciar_combate,
    salvar_combate,
)
from utils.jogo.feiticos_combate import normalizar_perfil
from utils.jogo.penalidades import rolar_d20
from utils.jogo.uso_feiticos import (
    CandidatoFeitico,
    alvos_do_feitico,
    aplicar_feitico,
    rolar_cura,
    sugerir_feiticos,
)

ESCUDO = {
    "tipos": ["Proteção"],
    "protecao": {"pv": "4", "cobertura": "Lampejos", "reducao": ""},
    "duracao": {"valor": "2", "unidade": "Rodada"},
}


def perfil(**campos):
    return normalizar_perfil(campos)


def item(nome: str, dados: dict | None = None, descricao: str = "") -> ItemIndice:
    entrada = EntradaBiblioteca(nome, descricao, {})
    if dados is not None:
        entrada.perfil_combate = perfil(**dados)
    return ItemIndice(nome, entrada, nome)


def cena():
    combate = criar_combate(1)
    combate.participantes = [
        participante("Ana", EQUIPE_ALIADOS, bonus=9),
        participante("Beto", EQUIPE_ALIADOS, bonus=5),
        participante("Vilão", EQUIPE_OPONENTES, bonus=1),
    ]
    iniciar_combate(combate, lambda *_: 10)
    return combate, *combate.participantes


class BarreiraTests(unittest.TestCase):
    def test_ataque_tira_um_e_critico_tira_dois(self) -> None:
        combate, ana, beto, _ = cena()
        aplicar_feitico(combate, ana.identificador, beto.identificador, "Protego", perfil(**ESCUDO))
        barreira = barreiras_ativas(beto)[0]
        atingir_barreira(combate, beto.identificador, barreira["id"], critico=False)
        self.assertEqual(barreira["pv"], 3)
        atingir_barreira(combate, beto.identificador, barreira["id"], critico=True)
        self.assertEqual(barreira["pv"], 1)
        texto = atingir_barreira(combate, beto.identificador, barreira["id"], critico=False)
        self.assertIn("quebrou", texto)
        self.assertEqual(beto.efeitos, [])
        with self.assertRaises(ValueError):
            atingir_barreira(combate, beto.identificador, barreira["id"], critico=False)

    def test_acumulo(self) -> None:
        for regra, quantidade, pv in (("Não acumula", 1, 3), ("", 1, 4), ("Acumula", 2, 3)):
            with self.subTest(regra=regra):
                combate, ana, beto, _ = cena()
                dados = perfil(**ESCUDO)
                dados["acumulo"] = regra
                alvo = (combate, ana.identificador, beto.identificador, "Protego", dados)
                aplicar_feitico(*alvo)
                atingir_barreira(
                    combate, beto.identificador, beto.efeitos[0]["id"], critico=False
                )
                aplicar_feitico(*alvo)
                self.assertEqual(len(beto.efeitos), quantidade)
                self.assertEqual(beto.efeitos[0]["pv"], pv)


class RodadasTests(unittest.TestCase):
    def test_barreira_em_si_dura_duas_rodadas_completas(self) -> None:
        combate, ana, _, _ = cena()
        aplicar_feitico(combate, ana.identificador, ana.identificador, "Protego", perfil(**ESCUDO))
        for _ in range(6):
            avancar_turno(combate)
            self.assertTrue(barreiras_ativas(ana))
        avancar_turno(combate)
        self.assertFalse(barreiras_ativas(ana))

    def test_dano_por_rodada_conta_para_o_conjurador_e_termina(self) -> None:
        combate, ana, _, vilao = cena()
        dados = perfil(
            tipos=["Dano"], dano={"inicial": "1d6", "sustentado": "+2"},
            duracao={"valor": "2", "unidade": "Turno"},
        )
        aplicar_feitico(combate, ana.identificador, vilao.identificador, "Incêndio", dados)
        self.assertEqual(vilao.pv_atual, 20)
        for _ in range(9):
            avancar_turno(combate)
        self.assertEqual(vilao.pv_atual, 16)
        self.assertEqual(ana.dano_causado, 4)
        self.assertEqual(vilao.efeitos, [])

    def test_cura_por_rodada_levanta_quem_caiu(self) -> None:
        combate, ana, beto, _ = cena()
        dados = perfil(
            tipos=["Cura"], cura={"formula": "2", "recurso": "vida", "continua": "6", "rodadas": "2"}
        )
        aplicar_feitico(combate, ana.identificador, beto.identificador, "Asclépio", dados)
        beto.pv_atual = 0
        self.assertIs(avancar_turno(combate), beto)
        self.assertEqual(beto.pv_atual, 6)
        self.assertIn("recuperou 6", embed_combate(combate).description)

    def test_sustentado_termina_quando_conjurador_cai(self) -> None:
        combate, ana, _, vilao = cena()
        dados = perfil(
            tipos=["Controle"], ativacao="Sustentada",
            efeito_combate={"condicao": "Impedido", "regra": ""},
        )
        aplicar_feitico(combate, ana.identificador, vilao.identificador, "Laço", dados)
        self.assertEqual(len(vilao.efeitos), 1)
        aplicar_dano_combate(combate, vilao.identificador, ana.identificador, 50, "Raio")
        self.assertEqual(vilao.efeitos, [])

    def test_efeitos_sobrevivem_ao_salvar_e_combate_antigo_abre(self) -> None:
        combate, ana, beto, _ = cena()
        aplicar_feitico(combate, ana.identificador, beto.identificador, "Protego", perfil(**ESCUDO))
        with tempfile.TemporaryDirectory() as pasta:
            caminho = Path(pasta) / "combate.md"
            salvar_combate(combate, caminho)
            lido = carregar_combate(caminho)
            self.assertEqual(barreiras_ativas(lido.participantes[1])[0]["pv"], 4)
            linhas = caminho.read_text(encoding="utf-8").splitlines()
            indice = next(i for i, linha in enumerate(linhas) if '"efeitos"' in linha)
            dados = json.loads(linhas[indice].removeprefix("- "))
            for registro in dados["participantes"]:
                registro.pop("efeitos")
            linhas[indice] = "- " + json.dumps(dados)
            caminho.write_text("\n".join(linhas), encoding="utf-8")
            self.assertEqual(carregar_combate(caminho).participantes[1].efeitos, [])

    def test_encerrar_efeito(self) -> None:
        combate, ana, beto, _ = cena()
        aplicar_feitico(combate, ana.identificador, beto.identificador, "Protego", perfil(**ESCUDO))
        encerrar_efeito(combate, beto.efeitos[0]["id"])
        self.assertEqual(beto.efeitos, [])


class CuraEAlvosTests(unittest.TestCase):
    def test_formulas_escritas_nas_fichas(self) -> None:
        for formula, esperado in (
            ("2d6+4+med de cura", 13), ("4+bônus de med. de cura", 7),
            ("3d6+Bônus de Med. de Cura", 12), ("1d4+Med de Cura", 6),
        ):
            with self.subTest(formula=formula):
                self.assertEqual(rolar_cura(formula, 3, lambda *_: 3)[0], esperado)
        with self.assertRaises(ValueError):
            rolar_cura("a critério do mestre", 3)

    def test_cura_nao_passa_do_maximo(self) -> None:
        combate, ana, beto, _ = cena()
        beto.pv_atual = 18
        dados = perfil(tipos=["Cura"], cura={"formula": "9", "recurso": "vida"})
        linhas = aplicar_feitico(combate, ana.identificador, beto.identificador, "Cura", dados)
        self.assertEqual(beto.pv_atual, 20)
        self.assertIn("2 PV", linhas[0])

    def test_quem_pode_receber(self) -> None:
        combate, ana, beto, vilao = cena()
        for dados, esperado in (
            ({"tipos": ["Cura"]}, [ana, beto]),
            ({"tipos": ["Proteção"], "alcance": "Pessoal"}, [ana]),
            ({"tipos": ["Proteção"], "alcance": "Contato", "alvo": "Indivíduo"}, [ana, beto]),
            ({"tipos": ["Utilidade", "Controle"]}, [vilao, ana, beto]),
            ({"tipos": ["Dano"]}, [vilao]),
            ({"tipos": ["Utilidade"]}, [vilao, ana, beto]),
        ):
            with self.subTest(dados=dados):
                self.assertEqual(alvos_do_feitico(combate, ana, dados), esperado)

    def test_dados_de_cura_nao_viram_dano(self) -> None:
        self.assertEqual(
            _dano_feitico(item("Episkey", descricao="Trata lesões.\n**1d4+Med de Cura**")),
            "",
        )


class SugestaoTests(unittest.TestCase):
    def candidatos(self):
        return [
            CandidatoFeitico("Raio", perfil(tipos=["Dano"], dano={"inicial": "2d6"}), 12, 5),
            CandidatoFeitico("Difícil", perfil(tipos=["Dano"], dano={"inicial": "9d6"}), 30, 1),
            CandidatoFeitico("Cura", perfil(tipos=["Cura"], cura={"formula": "1d4"}), 12, 5),
            CandidatoFeitico("Escudo", perfil(**ESCUDO), 12, 5),
        ]

    def test_muda_com_a_situacao(self) -> None:
        combate, ana, beto, _ = cena()
        nomes = [s.nome for s in sugerir_feiticos(combate, ana, self.candidatos())]
        self.assertEqual(nomes, ["Raio", "Escudo"])
        beto.pv_atual = 3
        sugestoes = sugerir_feiticos(combate, ana, self.candidatos())
        self.assertEqual(sugestoes[0].nome, "Cura")
        self.assertIn("Beto está com 3/20", sugestoes[0].motivo)
        aplicar_feitico(combate, ana.identificador, ana.identificador, "Escudo", perfil(**ESCUDO))
        nomes = [s.nome for s in sugerir_feiticos(combate, ana, self.candidatos())]
        self.assertEqual(nomes, ["Cura", "Raio"])


class FluxoDiscordTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.combate, self.ana, self.beto, self.vilao = cena()
        for pessoa in self.combate.participantes:
            pessoa.tipo_ficha = "personagem"
        self.cog = CombateCog(commands.Bot(command_prefix="!", intents=discord.Intents.none()))
        self.cog.localizar = lambda _: (self.combate, Path("combate.json"))

        async def mutar(_, operacao):
            operacao(self.combate)
            return self.combate

        self.cog.mutar = mutar
        self.cog.atualizar_mensagem = AsyncMock()
        self.cog.publicar_atualizacao = AsyncMock()
        self.cog.atualizar_painel_acao = AsyncMock()
        self.cog.remover_atualizacao_acao = AsyncMock()
        self.feiticos = {
            "Protego": item("Protego", ESCUDO),
            "Episkey": item("Episkey", {"tipos": ["Cura"], "cura": {"formula": "4+med de cura"}}),
            "Raio": item("Raio", {"tipos": ["Dano"], "dano": {"inicial": "2d6"}}),
            "Laço": item(
                "Laço",
                {"tipos": ["Controle"], "efeito_combate": {"condicao": "Impedido", "regra": ""}},
            ),
        }
        self.ficha = FichaPersonagem("Teste", "Estudantes", "--", "--", "--")
        for alvo, valor in (
            ("_encontrar_feitico_combate", self.feiticos.get),
            ("_ficha_participante", lambda _: self.ficha),
        ):
            remendo = patch(f"comandos.jogo.combate.{alvo}", side_effect=valor)
            remendo.start()
            self.addCleanup(remendo.stop)

    async def atacar(self, nome, alvo, *, dado=15, critico=False, tipo="feitico"):
        self.ana.acao_padrao_usada = False
        return await self.cog.resolver_ataque(
            "x", self.ana.identificador, alvo.identificador, tipo=tipo, nome=nome, bonus=5,
            total=20, dado=dado, critico=critico, cd=10, lampejo=False, dano="2d6",
        )

    def interacao(self):
        mensagem = SimpleNamespace(id=5, embeds=[discord.Embed()], edit=AsyncMock())
        return SimpleNamespace(
            message=mensagem, user=SimpleNamespace(id=1),
            response=SimpleNamespace(
                defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()
            ),
            followup=SimpleNamespace(send=AsyncMock()),
            edit_original_response=AsyncMock(),
        )

    async def test_cura_em_aliado_nao_pede_reacao(self) -> None:
        self.beto.pv_atual = 5
        _, embed, view = await self.atacar("Episkey", self.beto)
        self.assertIsNone(view)
        self.assertGreater(self.beto.pv_atual, 5)
        self.assertIn("usa Episkey em Beto", embed.title)
        self.assertIsNone(self.cog.publicar_atualizacao.await_args.args[2:] or None)

    async def test_barreira_segura_com_critico_natural_e_externo(self) -> None:
        for dado, critico in ((20, False), (None, True)):
            with self.subTest(dado=dado):
                self.vilao.efeitos.clear()
                aplicar_feitico(
                    self.combate, self.vilao.identificador, self.vilao.identificador,
                    "Protego", perfil(**ESCUDO),
                )
                await self.atacar("Raio", self.vilao, dado=dado, critico=critico)
                view = self.cog.publicar_atualizacao.await_args.args[2]
                self.assertIsInstance(view, BarreiraAtaqueView)
                interacao = self.interacao()
                await view.children[0].callback(interacao)
                self.assertEqual(barreiras_ativas(self.vilao)[0]["pv"], 2)
                self.assertIn("2 PV", interacao.message.embeds[0].fields[-1].value)
                await view.children[-1].callback(interacao)
                self.assertIsInstance(
                    interacao.response.edit_message.await_args.kwargs["view"], ReacaoAtaqueView
                )

    async def test_condicao_entra_quando_o_alvo_nao_reage(self) -> None:
        await self.atacar("Laço", self.vilao)
        view = self.cog.publicar_atualizacao.await_args.args[2]
        self.assertIsInstance(view, ReacaoAtaqueView)
        self.assertEqual(self.vilao.efeitos, [])
        await view.nao_reagir(self.interacao())
        self.assertEqual(self.vilao.efeitos[0]["condicao"], "Impedido")
        self.assertIn("Impedido", str(embed_acoes_turno(self.vilao).to_dict()))
        self.assertIn("Impedido", str(embed_combate(self.combate).to_dict()))

    async def test_ataque_usa_a_penalidade_de_quem_ataca(self) -> None:
        self.ana.efeitos = [
            {"id": "1", "tipo": "condicao", "nome": "Ofuscar", "condicao": "Cego",
             "texto": "-3 em ataques", "conjurador_id": "v", "rodadas": 2}
        ]
        view = SelecionarAlvoAtaqueView(
            self.cog, 1, "x", self.ana.identificador, tipo="feitico", nome="Raio", bonus=5, cd=1,
            lampejo=False, dano="2d6", externo=False,
        )
        view.seletor._values = [self.vilao.identificador]
        interacao = self.interacao()
        with patch("utils.jogo.penalidades.random.randint", return_value=10):
            await view.selecionar(interacao)
        embed = interacao.edit_original_response.await_args.kwargs["embed"]
        self.assertIn("Total: `12`", embed.description)
        self.assertIn("-3 por Ofuscar", embed.description)

    async def test_magia_nao_verbal_tira_a_penalidade_de_um_feitico(self) -> None:
        self.ana.efeitos = [
            {"id": "1", "tipo": "condicao", "nome": "Travalingua", "condicao": "",
             "texto": "debuff de 1d4+1 ao tentar realizar feitiços verbais", "rodadas": 2}
        ]
        verbal = {"acao", "ataque", "feitico"}
        self.assertLess(rolar_d20(self.ana, 0, verbal).ajuste, 0)
        self.assertEqual(rolar_d20(self.ana, 0, {"acao", "ataque"}).ajuste, 0)
        self.ana.ph_atual = 5
        ativar_habilidade_combate(
            self.combate, self.ana.identificador, "Magia Não-Verbal", "Sem falar.", 2
        )
        self.assertEqual(self.ana.ph_atual, 3)
        self.assertIn("sem falar", str(embed_acoes_turno(self.ana).to_dict()))
        self.assertEqual(rolar_d20(self.ana, 0, verbal).ajuste, 0)
        _, embed, _ = await self.atacar("Raio", self.vilao, dado=None)
        self.assertIn("Lançado sem falar", embed.description)
        self.assertNotIn("Travalingua", embed.description)
        self.assertFalse(self.ana.magia_nao_verbal)
        _, embed, _ = await self.atacar("Raio", self.vilao, dado=None)
        self.assertIn("Travalingua", embed.description)

    async def test_arma_nao_gasta_a_magia_nao_verbal(self) -> None:
        self.ana.magia_nao_verbal = True
        await self.atacar("Espada", self.vilao, tipo="arma")
        self.assertTrue(self.ana.magia_nao_verbal)

    async def abrir_area(self, nome: str, *, total=20, mestre=True):
        self.canal = SimpleNamespace(send=AsyncMock())
        self.cog._canal_combate = AsyncMock(return_value=self.canal)
        self.ana.acao_padrao_usada = False
        return await self.cog.conjurar_area(
            "x", self.ana.identificador, nome=nome, bonus=5, total=total, dado=15, cd=10,
            dano="2d6", painel_privado=SimpleNamespace(id=9),
            painel_usuario_id=self.combate.moderador_id if mestre else 77,
        )

    async def confirmar_area(self, view, *alvos):
        view.escolhidos[0] = [alvo.identificador for alvo in alvos]
        interacao = self.interacao()
        await view.confirmar(interacao)
        return interacao

    async def test_area_hostil_abre_reacao_para_cada_alvo_inclusive_aliado(self) -> None:
        self.feiticos["Onda"] = item(
            "Onda", {"tipos": ["Dano"], "alvo": "Área", "area": "6 m", "dano": {"inicial": "2d6"}}
        )
        _, _, view = await self.abrir_area("Onda")
        self.assertIsInstance(view, AlvosAreaView)
        self.assertEqual(len(view.children[0].options), 3)
        self.assertTrue(self.ana.acao_padrao_usada)
        interacao = await self.confirmar_area(view, self.beto, self.vilao)
        self.assertEqual(self.canal.send.await_count, 2)
        titulos = [chamada.kwargs["embed"].title for chamada in self.canal.send.await_args_list]
        self.assertIn("Beto", titulos[0])
        self.assertIn("Vilão", titulos[1])
        for chamada in self.canal.send.await_args_list:
            self.assertIsInstance(chamada.kwargs["view"], ReacaoAtaqueView)
        resumo = interacao.edit_original_response.await_args.kwargs["embed"]
        self.assertIn("Beto, Vilão", [campo.value for campo in resumo.fields])

    async def test_area_de_cura_aplica_direto_em_todos(self) -> None:
        self.feiticos["Chuva"] = item(
            "Chuva", {"tipos": ["Cura"], "alvo": "Múltiplos", "cura": {"formula": "3"}}
        )
        self.ana.pv_atual = self.beto.pv_atual = 5
        _, _, view = await self.abrir_area("Chuva")
        await self.confirmar_area(view, self.ana, self.beto)
        self.assertEqual((self.ana.pv_atual, self.beto.pv_atual), (8, 8))
        self.canal.send.assert_not_awaited()

    async def test_area_de_jogador_espera_o_mestre_e_falha_nao_pede_alvos(self) -> None:
        self.feiticos["Onda"] = item("Onda", {"tipos": ["Dano"], "alvo": "Múltiplos"})
        _, _, view = await self.abrir_area("Onda", mestre=False)
        self.assertIsNone(view)
        painel = self.canal.send.await_args.kwargs["view"]
        self.assertIsInstance(painel, AlvosAreaView)
        interacao = self.interacao()
        interacao.user = SimpleNamespace(id=77)
        self.assertFalse(await painel.interaction_check(interacao))
        interacao.user = SimpleNamespace(id=self.combate.moderador_id)
        self.assertTrue(await painel.interaction_check(interacao))
        _, embed, view = await self.abrir_area("Onda", total=3)
        self.assertIsNone(view)
        self.canal.send.assert_not_awaited()
        self.assertIn("falhou", embed.footer.text)

    async def test_executar_reconhece_feitico_em_area(self) -> None:
        self.feiticos["Onda"] = item("Onda", {"tipos": ["Dano"], "alvo": "Múltiplos"})
        self.cog._canal_combate = AsyncMock(return_value=SimpleNamespace(send=AsyncMock()))
        view = ExecutarAtaqueView(
            self.cog, 1, "x", self.ana.identificador, tipo="feitico", nome="Onda", bonus=0, cd=1
        )
        interacao = self.interacao()
        await view.children[0].callback(interacao)
        self.assertIsInstance(
            interacao.edit_original_response.await_args.kwargs["view"], AlvosAreaView
        )

    async def test_escudo_como_reacao_segura_e_permanece(self) -> None:
        for total, critico, pv in ((20, False, 3), (20, True, 2), (1, False, None)):
            with self.subTest(total=total, critico=critico):
                self.vilao.efeitos.clear()
                mensagem = self.interacao().message
                await self.cog.publicar_contra_feitico(
                    "x", 5, self.vilao.identificador, "Protego", total, 10, "d20",
                    self.ana.identificador, "Laço", "", mensagem_direta=mensagem,
                    embed_base=discord.Embed(), critico=critico,
                )
                barreiras = barreiras_ativas(self.vilao)
                self.assertEqual(barreiras[0]["pv"] if barreiras else None, pv)
                self.assertEqual(any(e.get("condicao") for e in self.vilao.efeitos), pv is None)

    async def test_defesa_como_reacao_diz_so_bloqueado(self) -> None:
        self.feiticos["Laço"].entrada.perfil_combate["bloqueio"] = ["Protego"]
        for ataque, defesa, titulo, texto in (
            ("Laço", True, "Defesa — Protego", "**Bloqueado.**"),
            ("Raio", True, "Defesa — Protego", "se o mestre confirmar"),
            ("Raio", False, "Contra-feitiço — Protego", "Execução bem-sucedida"),
        ):
            with self.subTest(ataque=ataque, defesa=defesa):
                self.vilao.efeitos.clear()
                mensagem = self.interacao().message
                await self.cog.publicar_contra_feitico(
                    "x", 5, self.vilao.identificador, "Protego", 20, 10, "d20",
                    self.ana.identificador, ataque, "", mensagem_direta=mensagem,
                    embed_base=discord.Embed(), defesa=defesa,
                )
                campo = mensagem.edit.await_args.kwargs["embed"].fields[0]
                self.assertEqual(campo.name, titulo)
                self.assertIn(texto, campo.value)

    async def test_barreira_mostra_quando_a_ficha_diz_que_ela_bloqueia(self) -> None:
        aplicar_feitico(
            self.combate, self.vilao.identificador, self.vilao.identificador,
            "Protego", perfil(**ESCUDO),
        )
        for registradas, avisa in (([], False), (["Protego"], True)):
            self.feiticos["Raio"].entrada.perfil_combate["bloqueio"] = registradas
            await self.atacar("Raio", self.vilao)
            embed = self.cog.publicar_atualizacao.await_args.args[1]
            self.assertEqual("Protego bloqueia este feitiço" in str(embed.to_dict()), avisa)

    def defesas_da_ficha(self):
        """Ficha do 4º ano, com aptidão só em Duelos, e as defesas da biblioteca."""
        def feitico(nome, ano, categoria="Duelos", cd=16, **dados):
            novo = item(nome, dados)
            novo.entrada.campos.update({
                "Categoria": categoria, "Ano de desbloqueio": ano,
                "Dificuldade por ano": f"4º Ano: {cd}+",
            })
            return novo

        escudo = {"tipos": ["Proteção"], "protecao": {"pv": "4", "cobertura": "", "reducao": ""}}
        itens = [
            feitico("Escudo", "3º Ano", **escudo),
            feitico("Desvio", "3º Ano", defesa={"momento": "Reação"}),
            feitico("Muralha", "7º Ano", cd=25, **escudo),
            feitico("Sem Aptidão", "1º Ano", "Encantamentos", **escudo),
            feitico("Raio", "1º Ano", tipos=["Dano"], contramagia=["Desfaz"]),
            feitico("Desfaz", "1º Ano", tipos=["Utilidade"]),
        ]
        ficha = FichaPersonagem.__new__(FichaPersonagem)
        ficha.ano, ficha.aptidoes = "4º Ano", {"Duelos": 2, "Encantamentos": 0}
        ficha.grupo, ficha.tipo_npc, ficha.especie_npc = "Grifinória", "", ""
        return ficha, itens

    async def test_reacoes_mostram_tudo_e_somam_quatro(self) -> None:
        ficha, itens = self.defesas_da_ficha()
        raio = next(opcao for opcao in itens if opcao.nome == "Raio")
        with (
            patch("comandos.jogo.combate.carregar_todos_feiticos", return_value=itens),
            patch("comandos.jogo.combate._encontrar_feitico_combate", return_value=raio),
        ):
            contras, defesas = _reacoes_ao_feitico(ficha, "Raio", lampejo=False)
            self.assertEqual([(o.item.nome, o.cd) for o in contras], [("Desfaz", 16)])
            # A defesa que já é de reação não ganha +4; sem aptidão ou de outro ano, aparece.
            self.assertEqual(
                [(o.item.nome, o.cd, o.ano_superior) for o in defesas],
                [
                    ("Desvio", 16, False), ("Escudo", 20, False),
                    ("Sem Aptidão", 20, False), ("Muralha", 29, True),
                ],
            )
            raio.entrada.perfil_combate["bloqueio"] = ["Muralha"]
            _, defesas = _reacoes_ao_feitico(ficha, "Raio", lampejo=False)
        menus = _menus_de_reacao(defesas, None)
        self.assertEqual(
            [[opcao.label for opcao in menu.options] for menu in menus],
            [["Muralha"], ["Desvio", "Escudo", "Sem Aptidão"]],
        )
        self.assertEqual([len(m.options) for m in _menus_de_reacao(defesas[:1] * 30, None)], [25, 5])

    async def test_aumento_escrito_na_ficha_vale_mais_que_o_padrao(self) -> None:
        for defesa, esperado in (
            ({"momento": "Antecipada"}, 4),
            ({"momento": "Ambas", "ajuste_cd_reacao": 6}, 6),
            ({"momento": "Reação"}, 0),
        ):
            with self.subTest(defesa=defesa):
                self.assertEqual(_ajuste_cd_reacao(item("X", {"defesa": defesa})), esperado)

    async def test_botao_de_defesa_como_reacao_abre_com_a_cd(self) -> None:
        ficha, itens = self.defesas_da_ficha()
        ficha.aptidoes = {}
        self.ana.acao_padrao_usada = False
        with (
            patch("comandos.jogo.combate.carregar_todos_feiticos", return_value=itens),
            patch("comandos.jogo.combate._encontrar_feitico_combate", return_value=itens[4]),
            patch("comandos.jogo.combate._ficha_participante", return_value=ficha),
            patch("comandos.jogo.combate._armas_participante", return_value=[]),
        ):
            turno = TipoAtaqueView(self.cog, 1, "x", self.ana.identificador)
            self.assertEqual([b.label for b in turno.children], ["Feitiço", "Voltar"])
            reacao = ReacaoAtaqueView(
                self.cog, "x", self.vilao.identificador, 15, tipo="feitico", lampejo=False,
                nome_ataque="Raio",
            )
            botoes = {botao.label: botao for botao in reacao.children}
            self.assertIn("Contra-feitiço", botoes)
            interacao = self.interacao()
            await botoes["Defesa como reação"].callback(interacao)
            menu = interacao.response.edit_message.await_args.kwargs["view"].children[0]
            self.assertEqual(
                menu.options[-1].description, "CD 29 (inclui +4 pela reação) • feitiço do 7º Ano"
            )
            menu._values = [menu.options[-1].value]
            await menu.callback(interacao)
        aberta = interacao.response.edit_message.await_args.kwargs["view"]
        self.assertEqual((aberta.nome, aberta.cd, aberta.defesa), ("Muralha", 29, True))

    async def test_pv_so_indica_defesa_se_a_ficha_fala_em_proteger(self) -> None:
        for nome, texto, defesa in (
            ("Specullum", "Desvia feitiços básicos.", True),
            ("Escudo Novo", "Ergue um escudo.\n**PV: 4.**", True),
            ("Lupus Ferinus", "Conjura um lobo que ataca.\n**PV: 4.**", False),
        ):
            with self.subTest(nome=nome):
                item = SimpleNamespace(nome=nome, entrada=EntradaBiblioteca(nome, texto, {}))
                self.assertEqual(_eh_defesa(item), defesa)

    async def test_so_bruxos_e_mesticos_usam_feiticos(self) -> None:
        self.ana.acao_padrao_usada = False
        for grupo, tipo, especie, aptidoes, usa in (
            ("Sonserina", "", "", {}, True),
            ("NPCs", "Bruxo(a)", "", {}, True),
            ("NPCs", "Semi-Humano", "Meio-gigante e bruxo", {}, True),
            ("NPCs", "Semi-Humano", "Meio-veela", {"Duelos": 1}, True),
            ("NPCs", "Semi-Humano", "Centauro", {"Duelos": 0}, False),
            ("NPCs", "Humano/Trouxa", "", {}, False),
            ("NPCs", "Espírito", "", {}, False),
        ):
            ficha, itens = self.defesas_da_ficha()
            ficha.grupo, ficha.tipo_npc, ficha.especie_npc = grupo, tipo, especie
            ficha.aptidoes = aptidoes
            with (
                self.subTest(tipo=tipo, especie=especie),
                patch("comandos.jogo.combate.carregar_todos_feiticos", return_value=itens),
                patch("comandos.jogo.combate._encontrar_feitico_combate", return_value=itens[4]),
                patch("comandos.jogo.combate._ficha_participante", return_value=ficha),
                patch("comandos.jogo.combate._armas_participante", return_value=[]),
            ):
                turno = TipoAtaqueView(self.cog, 1, "x", self.ana.identificador)
                reacao = ReacaoAtaqueView(
                    self.cog, "x", self.vilao.identificador, 15, tipo="feitico", lampejo=False,
                    nome_ataque="Raio",
                )
                self.assertEqual("Feitiço" in [b.label for b in turno.children], usa)
                rotulos = [b.label for b in reacao.children]
                self.assertEqual("Defesa como reação" in rotulos, usa)
                self.assertEqual("Contra-feitiço" in rotulos, usa)

    async def test_lista_de_alvos_e_menu_de_sugestoes(self) -> None:
        base = dict(tipo="feitico", bonus=0, cd=10, lampejo=False, dano="", externo=False)
        view = SelecionarAlvoAtaqueView(
            self.cog, 1, "x", self.ana.identificador, nome="Episkey", **base
        )
        self.assertEqual(
            {opcao.label for opcao in view.children[0].options}, {"Ana", "Beto"}
        )
        with (
            patch(
                "comandos.jogo.combate.carregar_todos_feiticos",
                return_value=list(self.feiticos.values()),
            ),
            patch("comandos.jogo.combate._feitico_disponivel_para_ficha", return_value=True),
            patch("comandos.jogo.combate._cd_feitico_por_ficha", return_value=(10, "1º ano")),
        ):
            menu = CategoriaFeiticoCombateView(self.cog, 1, "x", self.ana.identificador)
        opcoes = [opcao.label for opcao in menu.seletor_sugestoes.options]
        self.assertEqual(opcoes, ["Dano: Raio", "Controle: Laço", "Barreira: Protego"])

    async def test_controle_oferece_encerrar_so_com_efeitos(self) -> None:
        self.assertTrue(ControleCombateView(self.cog, 1, self.combate).efeitos.disabled)
        aplicar_feitico(
            self.combate, self.ana.identificador, self.ana.identificador, "Protego", perfil(**ESCUDO)
        )
        self.assertFalse(ControleCombateView(self.cog, 1, self.combate).efeitos.disabled)

    async def test_janela_externa_tem_o_numero_do_dado(self) -> None:
        modal = AtaqueExternoModal(
            self.cog, "x", self.ana.identificador, self.vilao.identificador,
            tipo="feitico", nome="Raio",
        )
        self.assertFalse(modal.natural.required)


if __name__ == "__main__":
    unittest.main()
