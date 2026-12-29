from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from comandos.biblioteca.revisar_feiticos import (
    ETAPAS,
    VIEWS_ETAPAS,
    AlvoView,
    DefesaContraView,
    DuracaoView,
    EditorFeiticoView,
    EstadoSelecaoContramagia,
    LancamentoView,
    LimparContramagiasView,
    ReacaoView,
    SeletorContramagiaFeiticoView,
    SessaoFeitico,
    TextosModal,
    TiposFeiticoView,
    _confirmar_selecao_contramagia,
    _mensagens_da_thread,
    classificacao_revisao,
    embeds_etapa,
    linhas_da_etapa,
    resumo_perfil,
    grupos_revisao,
    sincronizar_feiticos_completos,
)
from comandos.biblioteca.executar import SEPARADOR_EMBEDS, criar_embeds_entrada
from utils.fichas.publicacao_fichas import ErroPublicacaoFicha
from utils.geral.biblioteca import interpretar_markdown
from utils.jogo.leitura_feiticos import sugerir_opcoes
from utils.jogo.feiticos_combate import (
    alvo_reage,
    aplicar_perfil,
    TITULO_PROPRIEDADES,
    descricao_publica,
    efeitos_publicos,
    propriedades_magicas,
    separar_regras,
    extrair_perfil,
    linhas_do_feitico,
    limpar_mecanicas_legadas,
    normalizar_perfil,
    pendencias,
    perfil_vazio,
    salvar_revisao,
)


FICHA = """# Teste

Categoria:
Duelos

Ano de desbloqueio:
3º Ano

Grau de dificuldade:
Intermediário Ⅲ

Descrição:
Descrição oficial.
**2d6+2 de dano ígneo.**

Dificuldade por ano:
3º Ano: 14+
"""


def perfil_completo():
    perfil = perfil_vazio()
    perfil.update(
        {
            "estado": "completa",
            "mira": "Lampejo",
            "alcance": "Médio",
            "alvo": "Criatura",
            "tipo_acao": "Padrão",
            "ativacao": "Sustentada",
            "duracao": {"valor": "3", "unidade": "Turno"},
            "tipos": ["Dano", "Debuff"],
            "quem_reage": "O alvo",
            "conferidos": ["usos", "efeito", "momento", "alvos", "propria", "defesas"],
            "respostas": ["Esquiva", "Contra-feitiço"],
            "acumulo": "Não acumula",
            "encerramento": "Termina ao perder a concentração.",
            "efeitos": [{"tipo": "Debuff", "texto": "O alvo sofre -2 em Reflexo"}],
            "dano": {
                "inicial": "2d6+2",
                "tipo_inicial": "ígneo",
                "sustentado": "+2",
                "tipo_sustentado": "elétrico",
                "frequencia": "turno",
            },
        }
    )
    return normalizar_perfil(perfil)


class PerfilFeiticoCombateTests(unittest.TestCase):
    def _sessao(self, **mudancas) -> SessaoFeitico:
        perfil = {**perfil_completo(), **mudancas}
        return SessaoFeitico(Path("Teste.md"), "Duelos", perfil, "Descrição.")

    def test_resumo_tem_um_cartao_por_etapa_e_cabe_no_discord(self) -> None:
        sessao = self._sessao(
            mira="Especial", detalhes_mira="x" * 500, alcance="Especial",
            detalhes_alcance="x" * 300, alvo="Área", area="x" * 500,
            detalhes_resposta="x" * 300, encerramento="x" * 800,
            acumulo="Especial", detalhes_acumulo="x" * 300,
            contramagia=["Feitiço " + "x" * 60] * 25,
            efeito_combate={"condicao": "x" * 80, "regra": "x" * 300},
        )
        sessao.descricao = "x" * 4000
        sessao.lido_da_ficha = ("x" * 600,)
        embeds = resumo_perfil(sessao, "x" * 200)
        self.assertEqual(len(embeds), 1 + len(ETAPAS))
        self.assertLessEqual(sum(len(embed) for embed in embeds), 6000)
        for embed, etapa in zip(embeds[1:], ETAPAS):
            self.assertEqual(embed.title.removeprefix("✅ "), etapa.titulo)

    def test_cartao_pendente_nao_tem_marca_nem_lista_do_que_falta(self) -> None:
        sessao = SessaoFeitico(Path("Teste.md"), "Duelos", perfil_vazio(), "Descrição.")
        embeds = resumo_perfil(sessao)
        self.assertEqual(embeds[1].title, "Como é lançado")
        self.assertNotIn("Falta", embeds[1].description)
        # Nenhuma etapa começa pronta: até "nenhum" precisa ser respondido.
        self.assertFalse(any(embed.title.startswith("✅") for embed in embeds[1:]))

    def test_etapa_tem_cabecalho_feitico_e_situacao(self) -> None:
        for etapa in ETAPAS:
            cabecalho, feitico, situacao = embeds_etapa(self._sessao(), etapa.chave)
            self.assertIn(etapa.titulo, cabecalho.title)
            self.assertEqual((feitico.title, feitico.description), ("📖 Teste", "Descrição."))
            nomes = [campo.name for campo in situacao.fields]
            # A etapa das defesas sempre traz uma sugestão.
            esperado = ["✨ Sugestões para esta etapa"] if etapa.chave == "defesa" else []
            self.assertEqual(nomes, [*esperado, "Escolhido até agora", "Situação"])
            self.assertTrue(situacao.footer.text)

    def test_alvo_pessoal_antigo_vira_individuo(self) -> None:
        sessao = self._sessao(alvo="Pessoal")
        sessao.perfil = normalizar_perfil(sessao.perfil)
        self.assertEqual(sessao.perfil["alvo"], "Indivíduo")
        view = AlvoView(1, sessao)
        self.assertEqual([o.value for o in view.alvo.options if o.default], ["Indivíduo"])
        self.assertNotIn("Pessoal", [opcao.value for opcao in view.alvo.options])

    def test_opcoes_sugeridas_ficam_destacadas(self) -> None:
        sessao = self._sessao()
        sessao.sugestoes = sugerir_opcoes("Texto.\n**2d6 de dano ígneo.**")
        view = DuracaoView(1, sessao)
        marcadas = [
            opcao.value for menu in (view.unidade, view.encerramento, view.acumulo)
            for opcao in menu.options if opcao.emoji
        ]
        self.assertEqual(marcadas, ["Instantâneo", "Uso único (instantâneo)"])
        self.assertTrue(view.unidade.options[0].description.startswith("Sugestão: "))
        # A sugestão não troca o que a pessoa já escolheu.
        self.assertEqual([o.value for o in view.unidade.options if o.default], ["Turno"])
        campos = {campo.name for campo in embeds_etapa(sessao, "duracao")[-1].fields}
        self.assertIn("✨ Sugestões para esta etapa", campos)
        campos = {campo.name for campo in embeds_etapa(sessao, "alvo")[-1].fields}
        self.assertNotIn("✨ Sugestões para esta etapa", campos)

    def _usar(self, acao):
        """Executa um botão, menu ou janela e devolve o que o Discord receberia."""
        enviados = []

        async def edit_message(**dados):
            enviados.append(dados)

        async def send_modal(modal):
            enviados.append(modal)

        interacao = MagicMock()
        interacao.response.edit_message = edit_message
        interacao.response.send_modal = send_modal
        with patch.object(SessaoFeitico, "salvar_rascunho"):
            asyncio.run(acao(interacao))
        (enviado,) = enviados
        return enviado

    def _escolher(self, seletor, *valores):
        seletor._values = list(valores)
        return self._usar(seletor.callback)

    @staticmethod
    def _botao(view, rotulo):
        return next(i for i in view.children if getattr(i, "label", "") == rotulo)

    @staticmethod
    def _rotulos(view) -> list[str]:
        return [item.label for item in view.children if getattr(item, "label", None)]

    def test_trocar_um_menu_guarda_na_hora_e_mantem_os_outros(self) -> None:
        for campo, atributo, valor in (
            ("mira", "mira", "Contato"),
            ("tipo_acao", "acao", "Reação"),
            ("ativacao", "ativacao", "Instantânea"),
        ):
            with self.subTest(campo=campo):
                sessao = self._sessao()
                esperado = {
                    chave: sessao.perfil[chave] for chave in ("mira", "tipo_acao", "ativacao")
                }
                esperado[campo] = valor
                tela = self._escolher(getattr(LancamentoView(1, sessao), atributo), valor)
                self.assertEqual({chave: sessao.perfil[chave] for chave in esperado}, esperado)
                marcadas = [
                    opcao.value
                    for opcao in getattr(tela["view"], atributo).options
                    if opcao.default
                ]
                self.assertEqual(marcadas, [valor])

    def test_escolha_que_exige_texto_abre_a_janela_e_guarda(self) -> None:
        for view, atributo, valor, campo in (
            (LancamentoView, "mira", "Especial", "detalhes_mira"),
            (LancamentoView, "ativacao", "Preparada", "gatilho"),
            (AlvoView, "alcance", "Especial", "detalhes_alcance"),
            (AlvoView, "alvo", "Área", "area"),
            (AlvoView, "alvo", "Especial", "detalhes_alvo"),
            (ReacaoView, "quem", "Outro", "detalhes_quem_reage"),
            (ReacaoView, "respostas", "Especial", "detalhes_resposta"),
            (DuracaoView, "encerramento", "Condição específica", "encerramento"),
            (DuracaoView, "acumulo", "Especial", "detalhes_acumulo"),
        ):
            with self.subTest(campo=campo):
                sessao = self._sessao(
                    encerramento_tipo="Duração definida", encerramento="Frase pronta."
                )
                modal = self._escolher(getattr(view(1, sessao), atributo), valor)
                self.assertIsInstance(modal, TextosModal)
                self.assertEqual(list(modal.campos), [campo])
                self.assertTrue(modal.campos[campo].required)
                self.assertEqual(len(pendencias(sessao.perfil)), 1)

                modal.campos[campo]._value = " Texto livre. "
                tela = self._usar(modal.on_submit)
                self.assertIsInstance(tela["view"], view)
                self.assertEqual(pendencias(sessao.perfil), [])
                salvo = extrair_perfil(aplicar_perfil(FICHA, sessao.perfil))
                self.assertEqual(salvo[campo], "Texto livre.")

    def test_especial_aproveita_condicao_de_encerramento_ja_escrita(self) -> None:
        sessao = self._sessao(
            encerramento_tipo="Condição específica",
            encerramento="Termina quando o objeto é interceptado.",
        )
        tela = self._escolher(ReacaoView(1, sessao).respostas, "Contra-feitiço", "Especial")
        self.assertEqual(pendencias(sessao.perfil), [])
        self.assertIn("objeto é interceptado", str([embed.to_dict() for embed in tela["embeds"]]))

    def test_quem_observa_pode_reagir_no_lugar_do_alvo(self) -> None:
        sessao = self._sessao(encerramento_tipo="Duração definida")
        sessao.descricao = "Discreto.\n**Exige teste de percepção contra CD: 16**"
        self.assertTrue(alvo_reage(sessao.perfil))
        tela = self._escolher(ReacaoView(1, sessao).quem, "Quem observa o alvo")
        self.assertFalse(alvo_reage(sessao.perfil))
        modal = self._escolher(tela["view"].respostas, "Especial")
        self.assertEqual(
            modal.campos["detalhes_resposta"].default, "Exige teste de percepção contra CD: 16"
        )

    def test_duracao_definida_sem_duracao_fica_pendente(self) -> None:
        perfil = perfil_completo()
        perfil.update(ativacao="Instantânea", duracao={}, encerramento_tipo="Duração definida")
        self.assertIn("duração", pendencias(perfil))
        perfil["encerramento_tipo"] = "Uso único (instantâneo)"
        self.assertNotIn("duração", pendencias(perfil))

    def test_etapas_cobrem_todas_as_pendencias(self) -> None:
        conhecidas = {falta for etapa in ETAPAS for falta in etapa.pendencias}
        incompletos = [
            {},
            {"mira": "Especial", "alcance": "Especial", "alvo": "Especial", "ativacao": "Preparada"},
            {"alvo": "Área", "respostas": ["Especial"], "acumulo": "Especial", "quem_reage": "Outro"},
            {"duracao": {"unidade": "Turno"}, "tipos": ["Dano", "Cura", "Proteção", "Debuff"]},
            {"duracao": {"unidade": "Especial"}, "defesa": {"momento": "Reação"}},
            {"duracao": {"unidade": "Especial", "especial": "x", "em_combate": "1"}},
        ]
        encontradas = {falta for perfil in incompletos for falta in pendencias(perfil)}
        self.assertEqual(encontradas - conhecidas, set())
        self.assertEqual(conhecidas - encontradas, set())

    def test_nenhum_precisa_ser_escolhido_e_libera_a_etapa(self) -> None:
        sessao = self._sessao(conferidos=[])
        view = TiposFeiticoView(1, sessao)
        self.assertEqual(
            pendencias(sessao.perfil)[:2], ["se tem mais de um uso", "efeito no combate"]
        )
        self.assertTrue(self._botao(view, "Próxima ▶").disabled)
        view = self._usar(self._botao(view, "Só tem um uso").callback)["view"]
        view = self._usar(self._botao(view, "Nenhum efeito no combate").callback)["view"]
        self.assertFalse(self._botao(view, "Próxima ▶").disabled)

        view = DefesaContraView(1, sessao)
        self.assertFalse(any(opcao.default for opcao in view.momento.options))
        self.assertNotIn("Concluir e ver resumo ▶", self._rotulos(view))
        view = self._escolher(view.momento, "Não é defesa")["view"]
        view = self._usar(self._botao(view, "Não anula nenhum").callback)["view"]
        view = self._usar(self._botao(view, "Nenhum anula este").callback)["view"]
        self.assertEqual(pendencias(sessao.perfil), ["defesas que bloqueiam este"])
        view = self._usar(self._botao(view, "Nenhuma defesa bloqueia").callback)["view"]
        self.assertEqual(pendencias(sessao.perfil), [])
        self.assertIn("Concluir e ver resumo ▶", self._rotulos(view))
        salvo = extrair_perfil(aplicar_perfil(FICHA, sessao.perfil))
        self.assertEqual(pendencias(salvo), [])
        # Desmarcar, ou esvaziar uma lista preenchida, faz a pergunta voltar.
        view = self._usar(self._botao(view, "✅ Nenhuma defesa bloqueia").callback)["view"]
        self.assertEqual(pendencias(sessao.perfil), ["defesas que bloqueiam este"])
        self.assertIn("Nenhuma defesa bloqueia", self._rotulos(view))
        cheio = normalizar_perfil({**perfil_completo(), "bloqueio": ["Protego"]})
        self.assertEqual(pendencias(cheio), [])
        self.assertEqual(
            pendencias({**cheio, "bloqueio": []}), ["defesas que bloqueiam este"]
        )

    def test_lista_com_nomes_esconde_o_botao_nenhum(self) -> None:
        rotulos = self._rotulos(DefesaContraView(1, self._sessao(bloqueio=["Protego"])))
        self.assertIn("Remover das defesas", rotulos)
        self.assertFalse([item for item in rotulos if "Nenhuma defesa" in item])
        self.assertEqual(len(rotulos), len(set(rotulos)))

    def test_defesas_sugeridas_sao_aceitas_sem_perder_as_escolhidas_a_mao(self) -> None:
        sessao = self._sessao(bloqueio=["Escudo Meu"])
        sessao.defesas_lidas = (["Protego", "Fianto Duri", "Úmero Miratta"], {})
        view = DefesaContraView(1, sessao)
        tela = self._usar(self._botao(view, "✨ Defesas sugeridas (3)").callback)
        self.assertIn("A ficha confirma", str(tela["embeds"][0].to_dict()))
        tela = self._usar(self._botao(tela["view"], "Aceitar as confirmadas (2)").callback)
        self.assertEqual(sessao.perfil["bloqueio"], ["Escudo Meu", "Protego", "Fianto Duri"])
        self._escolher(tela["view"].menu, "Úmero Miratta")
        self.assertEqual(sessao.perfil["bloqueio"], ["Escudo Meu", "Úmero Miratta"])

    def test_feitico_que_nao_ataca_sugere_nenhuma_defesa(self) -> None:
        sessao = self._sessao(tipos=["Cura"], respostas=["Nenhuma"])
        self.assertEqual(DefesaContraView(1, sessao).sugeridas, [])
        texto = str(embeds_etapa(sessao, "defesa")[-1].to_dict())
        self.assertIn("não ataca ninguém", texto)

    def test_ninguem_reage_responde_a_etapa_inteira(self) -> None:
        sessao = self._sessao(quem_reage="", respostas=[], contramagia=["Finite Encantatem"])
        # O contra-feitiço entra sozinho na lista, mas não responde se há um teste.
        self.assertEqual(pendencias(sessao.perfil), ["quem reage", "resposta do alvo"])
        self._escolher(ReacaoView(1, sessao).quem, "Ninguém")
        self.assertEqual(pendencias(sessao.perfil), [])
        self.assertFalse(alvo_reage(sessao.perfil))

    def test_navegacao_percorre_as_etapas_e_volta_ao_resumo(self) -> None:
        sessao = self._sessao()
        view = VIEWS_ETAPAS[ETAPAS[0].chave](1, sessao)
        for etapa in ETAPAS[1:]:
            view = self._usar(view.proxima)["view"]
            self.assertEqual(view.chave, etapa.chave)
        self.assertNotIn("Próxima ▶", self._rotulos(view))
        self.assertEqual(self._usar(view.anterior)["view"].chave, ETAPAS[-2].chave)
        self.assertIsInstance(self._usar(view.resumo)["view"], EditorFeiticoView)

    def test_resumo_leva_a_etapa_que_falta_e_so_salva_completo(self) -> None:
        def salvar_bloqueado(view):
            return next(i.disabled for i in view.children if getattr(i, "label", "") == "Salvar e próximo")

        incompleta = EditorFeiticoView(1, self._sessao(alcance=""))
        self.assertTrue(salvar_bloqueado(incompleta))
        self.assertIsInstance(self._usar(incompleta.continuar)["view"], AlvoView)
        self.assertFalse(salvar_bloqueado(EditorFeiticoView(1, self._sessao())))

    def test_tipos_mostram_somente_as_mecanicas_escolhidas(self) -> None:
        rotulos = self._rotulos(TiposFeiticoView(1, self._sessao(tipos=["Dano"])))
        self.assertIn("Valores de Dano", rotulos)
        self.assertNotIn("Valores de Cura", rotulos)
        self.assertNotIn("Efeito no combate", rotulos)
        rotulos = self._rotulos(TiposFeiticoView(1, self._sessao(tipos=["Controle"])))
        self.assertIn("Efeito no combate", rotulos)

    def test_etapa_de_defesa_reune_os_contra_feiticos(self) -> None:
        sessao = self._sessao()
        sessao.perfil["defesa"]["momento"] = "Reação"
        rotulos = self._rotulos(DefesaContraView(1, sessao))
        for esperado in (
            "Detalhes da defesa", "Escolher feitiços que este anula",
            "Escolher feitiços que anulam este",
        ):
            self.assertIn(esperado, rotulos)

    def test_defesas_que_bloqueiam_ficam_separadas_dos_contra_feiticos(self) -> None:
        sessao = self._sessao(contramagia=["Finite Encantatem"])
        estado = EstadoSelecaoContramagia("defesas", ["Protego Totalum", "Protego"], [])
        with patch.object(SessaoFeitico, "salvar_rascunho"):
            _confirmar_selecao_contramagia(sessao, estado)
        self.assertEqual(sessao.perfil["bloqueio"], ["Protego Totalum", "Protego"])
        self.assertEqual(sessao.perfil["contramagia"], ["Finite Encantatem"])
        tela = "\n".join(linhas_da_etapa(sessao, "defesa"))
        self.assertIn("É anulado por: **Finite Encantatem**", tela)
        self.assertIn("É bloqueado por: **Protego Totalum, Protego**", tela)
        ficha = "\n".join(propriedades_magicas(sessao.perfil, "Teste"))
        self.assertIn("**Defesas contra Teste:** `Protego Totalum, Protego`", ficha)
        rotulos = self._rotulos(DefesaContraView(1, sessao))
        for esperado in ("Escolher defesas que bloqueiam este", "Remover das defesas"):
            self.assertIn(esperado, rotulos)

    def test_escolher_e_remover_uma_defesa_pelas_telas(self) -> None:
        sessao = self._sessao()
        grupo = ("Ano", "1º Ano", [Path("Protego.md"), Path("Lumos.md")])
        tela = SeletorContramagiaFeiticoView(1, sessao, "DCAT", grupo, "defesas")
        self.assertIsNone(tela.children[0].options[0].description)
        interacao = MagicMock(data={"values": ["Protego"]})
        interacao.response.edit_message = AsyncMock()
        asyncio.run(tela.selecionar(interacao))
        enviado = interacao.response.edit_message.await_args.kwargs
        self.assertIn("Defesas contra Teste:** Protego (pendente)", enviado["embed"].description)
        self._usar(enviado["view"].confirmar)
        self.assertEqual(sessao.perfil["bloqueio"], ["Protego"])
        self._usar(LimparContramagiasView(1, sessao, ["Protego"], destino="defesas").confirmar)
        self.assertEqual(sessao.perfil["bloqueio"], [])

    def test_perfil_antigo_sem_defesas_continua_valendo(self) -> None:
        perfil = perfil_completo()
        perfil.pop("bloqueio", None)
        self.assertEqual(normalizar_perfil(perfil)["bloqueio"], [])
        self.assertNotIn("Defesas contra", "\n".join(propriedades_magicas(perfil, "Teste")))

    def test_usos_saem_com_o_nome_e_o_efeito_uma_vez_so(self) -> None:
        # Caso real do Fragilis: o mesmo efeito guardado no uso, na regra e na reação.
        debuff = "ecebem debuff de 1d4+1 em todos os testes de Fortitude e +3 de dano"
        perfil = normalizar_perfil({
            "usos": [
                {"nome": "Objetos", "cd": "", "texto": "Reduz os Pontos de Vida do alvo para 2."},
                {"nome": "Seres vivos", "cd": "", "texto": f"R{debuff}."},
            ],
            "efeito_combate": {"condicao": "", "regra": f"Seres vivos r{debuff}"},
            "detalhes_resposta": f"Seres vivos: r{debuff}.",
        })
        self.assertEqual(
            linhas_do_feitico(perfil),
            [
                ("Objetos", "Reduz os Pontos de Vida do alvo para 2."),
                ("Seres vivos", f"R{debuff}."),
            ],
        )
        perfil["usos"][1]["nome"] = "Criaturas"
        self.assertEqual(len(linhas_do_feitico(perfil)), 2)
        perfil["detalhes_resposta"] = "O alvo faz um teste de Vontade para resistir."
        self.assertEqual(len(linhas_do_feitico(perfil)), 3)

    def test_todo_uso_com_cd_mostra_o_nome_e_a_cd(self) -> None:
        perfil = normalizar_perfil({"usos": [
            {"nome": "Objetos médios", "cd": "+2", "texto": "Objetos médios, como cadeiras."},
            {"nome": "Contra aranhas", "cd": "+2", "texto": "Causa mais dano."},
        ]})
        self.assertEqual(
            linhas_do_feitico(perfil),
            [
                ("Objetos médios (+2 CD)", "Objetos médios, como cadeiras."),
                ("Contra aranhas (+2 CD)", "Causa mais dano."),
            ],
        )

    def test_so_o_nome_do_uso_vira_rotulo_na_ficha(self) -> None:
        perfil = {"usos": [{"nome": "Objetos", "cd": "", "texto": "Objetos: perdem 2 PV."}]}
        descricao = "Luz.\n**Objetos: perdem 2 PV.**\n**Em caso de falha: o alvo cai.**"
        self.assertEqual(
            efeitos_publicos(descricao, perfil),
            ["**Objetos:** `perdem 2 PV.`\n`Em caso de falha: o alvo cai.`"],
        )

    def test_ficha_nova_vem_preenchida_e_ficha_salva_nao_muda(self) -> None:
        modulo = "comandos.biblioteca.revisar_feiticos."
        with tempfile.TemporaryDirectory() as pasta:
            raiz = Path(pasta)
            ficha = raiz / "Teste.md"
            ficha.write_text(FICHA, encoding="utf-8")
            with (
                patch(modulo + "PASTA_FEITICOS", raiz),
                patch(modulo + "ARQUIVO_RASCUNHOS", raiz / "rascunhos.json"),
            ):
                nova = SessaoFeitico.carregar(ficha, "Duelos")
                self.assertEqual(nova.perfil["dano"]["inicial"], "2d6+2")
                self.assertEqual(nova.lido_da_ficha, ("dano 2d6+2 ígneo",))
                self.assertFalse((raiz / "rascunhos.json").exists())

                perfil = {**perfil_completo(), "tipos": ["Utilidade"], "dano": {}}
                ficha.write_text(aplicar_perfil(FICHA, perfil), encoding="utf-8")
                salva = SessaoFeitico.carregar(ficha, "Duelos")
                self.assertEqual(salva.perfil["dano"]["inicial"], "")
                self.assertEqual(salva.lido_da_ficha, ())

    def test_selecao_agrupa_por_ano_sem_faixa_alfabetica(self) -> None:
        with tempfile.TemporaryDirectory() as pasta:
            raiz = Path(pasta)
            primeiro = raiz / "Zeta.md"
            terceiro = raiz / "Alfa.md"
            primeiro.write_text(FICHA.replace("3º Ano", "1ºAno"), encoding="utf-8")
            terceiro.write_text(FICHA, encoding="utf-8")

            grupos = grupos_revisao([terceiro, primeiro])

            self.assertEqual(
                [(tipo, rotulo) for tipo, rotulo, _ in grupos],
                [("Ano", "1º Ano"), ("Ano", "3º Ano")],
            )
            self.assertEqual(grupos[0][2], [primeiro])

    def test_ano_especial_preserva_informacao_da_ficha(self) -> None:
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = Path(pasta) / "Especial.md"
            arquivo.write_text(
                FICHA.replace("3º Ano", "Aulas de Transfiguração"),
                encoding="utf-8",
            )
            self.assertEqual(
                classificacao_revisao(arquivo),
                ("Ano", "Aulas de Transfiguração"),
            )

    def test_sem_ano_usa_vertente_oficial(self) -> None:
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = Path(pasta) / "Sombrio.md"
            arquivo.write_text(
                FICHA.replace(
                    "Ano de desbloqueio:\n3º Ano\n\n",
                    "Vertente:\nMaldições\n\n",
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                classificacao_revisao(arquivo),
                ("Vertente", "Maldições"),
            )

    def test_bloco_tecnico_roundtrip_preserva_campos_da_ficha(self) -> None:
        conteudo = aplicar_perfil(FICHA, perfil_completo())
        perfil = extrair_perfil(conteudo)
        entrada = interpretar_markdown(conteudo)

        self.assertEqual(perfil["mira"], "Lampejo")
        self.assertEqual(entrada.titulo, "Teste")
        self.assertEqual(entrada.campos["Categoria"], "Duelos")
        self.assertNotIn("GRIMORY_COMBATE", entrada.descricao)

    def test_publicacao_e_compacta_e_dano_fica_na_mesma_linha(self) -> None:
        texto = descricao_publica("Descrição oficial.", perfil_completo())
        self.assertEqual(texto.splitlines()[0], "Descrição oficial.")
        self.assertNotIn("\n\n", texto)
        propriedades = propriedades_magicas(perfil_completo())[0].splitlines()
        self.assertEqual(propriedades[0], "**Tipo de Feitiço:** `Lampejo`")
        self.assertIn("**Alcance:** `Médio`", propriedades)
        self.assertIn("**Alvo:** `Criatura`", propriedades)
        self.assertEqual(texto, "Descrição oficial.")
        self.assertIn(
            "**Dano:** `2d6+2 ígneo`\n**Dano contínuo:** `+2 elétrico por turno sustentado`",
            efeitos_publicos("Descrição oficial.", perfil_completo())[0],
        )

    def test_o_que_o_feitico_faz_fica_fora_das_propriedades(self) -> None:
        perfil = perfil_completo()
        perfil["efeito_combate"] = {"condicao": "Cego", "regra": "-1d4 em Pontaria."}
        perfil["cura"]["formula"] = "1d4+Med de Cura"
        perfil["protecao"]["pv"] = "4"
        antes = "\n".join(efeitos_publicos("Descrição.", perfil))
        depois = "\n".join(propriedades_magicas(perfil, "Teste"))
        ordem = [antes.index(t) for t in ("`-1d4 em Pontaria.`", "**Cura:** `1d4+Med de Cura`", "**Dano:** `2d6+2")]
        self.assertEqual(ordem, sorted(ordem))
        self.assertNotIn("Alcance", antes)
        self.assertIn("**Alcance:** `Médio`", depois)
        self.assertIn("Contra-feitiço de Teste", depois)
        self.assertNotIn("PV", antes)

    def test_pv_aparece_junto_da_duracao(self) -> None:
        for duracao, esperado in (
            ({"unidade": "Turno", "valor": "1d4+2"}, "**Duração:** `1d4+2 turnos` `Pv: 4`"),
            ({"unidade": "Instantâneo"}, "**Duração:** `Especial — Enquanto houver vida` `Pv: 4`"),
            ({}, "**Duração:** `Especial — Enquanto houver vida` `Pv: 4`"),
        ):
            with self.subTest(duracao=duracao):
                perfil = {"protecao": {"pv": "4"}, "duracao": duracao}
                self.assertEqual(propriedades_magicas(perfil), [esperado])

    def test_efeito_ja_escrito_na_descricao_nao_se_repete(self) -> None:
        perfil = perfil_completo()
        perfil["efeito_combate"] = {"condicao": "", "regra": "-1d4 em Pontaria"}
        texto = "\n".join(efeitos_publicos("Atrapalha.\n**-1d4 em Pontaria.**", perfil))
        self.assertEqual(texto.count("-1d4 em Pontaria"), 1)

    def test_frase_do_mestre_aparece_como_foi_escrita(self) -> None:
        perfil = perfil_completo()
        perfil["dano"] = {"inicial": "1d4+3", "tipo_inicial": "concussivo"}
        perfil["efeito_combate"] = {"condicao": "Desarmado", "regra": ""}
        frase = "Em caso de falha, é desarmado e ainda recebe 1d4+3 de dano concussivo."
        descricao = f"**Azaração**\nNarração.\n**{frase}**"
        self.assertEqual(descricao_publica(descricao, perfil), "***Azaração***\nNarração.")
        self.assertEqual(efeitos_publicos(descricao, perfil), [f"`{frase}`"])

    def test_subtitulo_fica_em_negrito_e_italico(self) -> None:
        for marca in ("*", "**", "***"):
            with self.subTest(marca=marca):
                texto = descricao_publica(f"{marca}Medibruxaria{marca}\nNarração.", None)
                self.assertEqual(texto, "***Medibruxaria***\nNarração.")

    def test_titulo_no_meio_da_descricao_continua_na_narracao(self) -> None:
        narracao, regras = separar_regras("Abertura.\n**Riscos**\nPode falhar.\n**Causa 1d4.**")
        self.assertEqual(narracao, "Abertura.\n**Riscos**\nPode falhar.")
        self.assertEqual(regras, ["Causa 1d4."])

    def test_efeitos_ficam_em_um_campo_acima_das_propriedades(self) -> None:
        entrada = interpretar_markdown(FICHA)
        entrada.descricao = "Narração.\n**Causa medo.**"
        self.assertEqual(
            criar_embeds_entrada(entrada, "feitico", "Teste")[0].description,
            "Narração.\n**Causa medo.**",
        )
        entrada.perfil_combate = perfil_completo()
        embed = criar_embeds_entrada(entrada, "feitico", "Teste")[0]
        self.assertEqual(embed.description, "Narração.")
        self.assertEqual(
            [campo.name for campo in embed.fields][:2], ["Efeitos:", "Propriedades Mágicas:"]
        )
        self.assertTrue(embed.fields[0].value.startswith("`Causa medo.`"))

    def test_frase_que_e_so_a_formula_vira_a_linha_com_rotulo(self) -> None:
        perfil = {"dano": {"inicial": "5d6", "tipo_inicial": "ígneo"}, "cura": {"formula": "1d4 de cura"}}
        for descricao, esperado in (
            ("**5d6 de dano ígneo.**", "**Cura:** `1d4`\n**Dano:** `5d6 ígneo`"),
            ("**Causa 5d6 de dano ígneo.**", "`Causa 5d6 de dano ígneo.`\n**Cura:** `1d4`"),
        ):
            with self.subTest(descricao=descricao):
                self.assertEqual(efeitos_publicos(descricao, perfil), [esperado])

    def test_bonus_de_medicina_de_cura_nao_e_cortado(self) -> None:
        for formula in ("4+bônus de med. de cura", "1d4+Med de Cura"):
            with self.subTest(formula=formula):
                self.assertEqual(
                    efeitos_publicos("", {"cura": {"formula": formula}}), [f"**Cura:** `{formula}`"]
                )

    def test_contra_feitico_nao_aparece_nos_efeitos(self) -> None:
        # Caso real do Reparo: a linha da ficha antiga saía como se fosse um efeito.
        linha = "Contra-feitiço: Reducto."
        for perfil, esperado in (
            ({"contramagia": ["Reducto"]}, ["`Conserta.`"]),
            ({"contramagia": [], "conferidos": ["propria"]}, ["`Conserta.`"]),
            # Sem resposta na revisão, a informação só existe nesta linha.
            ({"contramagia": []}, [f"`{linha}`\n`Conserta.`"]),
        ):
            with self.subTest(perfil=perfil):
                self.assertEqual(efeitos_publicos(f"**{linha}**\n**Conserta.**", perfil), esperado)
        self.assertIn(
            "**Contra-feitiço de Reparo:** `Reducto`",
            propriedades_magicas({"contramagia": ["Reducto"]}, "Reparo")[0],
        )

    def test_so_sai_dos_efeitos_o_que_as_propriedades_ja_mostram(self) -> None:
        cheio = {
            "contramagia": ["Reducto", "Reparifarge"], "alcance": "Médio", "alvo": "Objeto",
            "duracao": {"unidade": "Turno", "valor": "1d4+2"}, "protecao": {"pv": "4"},
        }
        for linha in (
            "Contra-feitiço: Reducto.", "Contra feitiço Reducto", "Contrafeitiço: Reducto e Reparifarge",
            "Contra-magia: Reducto.", "Durante 1d4+2 turnos ou até se quebrar.", "Duração: 1d4+2 turnos",
            "Alcance: Médio.", "Alvo: Objeto.",
        ):
            with self.subTest(linha=linha):
                self.assertEqual(efeitos_publicos(f"Narração.\n**{linha}**", cheio), [])
                self.assertIn(linha, efeitos_publicos(f"Narração.\n**{linha}**", {"tipos": ["Dano"]})[0])
        for linha in (
            "Contra-feitiço: Reducto. O alvo cai.",
            "Contra-feitiço que absorve lampejos.",
            "Durante 1d4+2 turnos, o alvo fica cego.",
            "Fora de combate, permanece por 2d8+4 minutos.",
            "Garras/Bico: 1d6+2 de dano cortante ou perfurante.",
        ):
            with self.subTest(linha=linha):
                self.assertIn(linha, efeitos_publicos(f"Narração.\n**{linha}**", cheio)[0])
        instantaneo = {"duracao": {"unidade": "Instantâneo"}}
        self.assertTrue(efeitos_publicos("**Durante 2 turnos.**", instantaneo))

    def test_efeito_longo_continua_sem_perder_texto(self) -> None:
        frase = " ".join(f"palavra{numero}" for numero in range(300)) + "."
        valores = efeitos_publicos(f"**{frase}**", {"tipos": ["Utilidade"]})
        self.assertGreater(len(valores), 1)
        self.assertTrue(all(len(valor) <= 1024 for valor in valores))
        self.assertEqual(" ".join(valores).replace("`", "").split(), frase.split())

    def test_sem_perfil_nao_ha_propriedades(self) -> None:
        self.assertEqual(descricao_publica("Só a descrição.", None), "Só a descrição.")
        self.assertEqual(propriedades_magicas(None), [])

    def test_propriedades_longas_respeitam_o_limite_do_campo(self) -> None:
        perfil = perfil_completo()
        perfil["contramagia"] = [f"Feitiço {numero}" for numero in range(60)]
        perfil["detalhes_alcance"] = "a" * 500
        valores = propriedades_magicas(perfil, "Teste")
        self.assertGreater(len(valores), 1)
        self.assertTrue(all(len(valor) <= 1024 for valor in valores))

    def test_sustentado_exige_vontade_na_mesma_cd(self) -> None:
        concentracao = perfil_completo()["concentracao"]
        self.assertTrue(concentracao["exigida"])
        self.assertEqual(concentracao["pericia"], "Vontade")
        self.assertEqual(concentracao["cd"], "Mesma CD do feitiço")

    def test_preparada_exige_gatilho(self) -> None:
        perfil = perfil_completo()
        perfil["ativacao"] = "Preparada"
        perfil["gatilho"] = ""
        self.assertIn("gatilho da magia preparada", pendencias(perfil))
        perfil["gatilho"] = "Quando alguém atravessar a barreira."
        self.assertNotIn("gatilho da magia preparada", pendencias(perfil))

    def test_migracao_preserva_alcance_alvo_e_area_legados(self) -> None:
        perfil = normalizar_perfil(
            {
                "mira": "Vínculo de sangue",
                "alcance": "Até o fim do castelo",
                "alvo": "",
                "area": "Círculo de 6 metros",
            }
        )
        self.assertEqual(perfil["versao"], 2)
        self.assertEqual(perfil["mira"], "Especial")
        self.assertEqual(perfil["detalhes_mira"], "Vínculo de sangue")
        self.assertEqual(perfil["alcance"], "Especial")
        self.assertEqual(perfil["detalhes_alcance"], "Até o fim do castelo")
        self.assertEqual(perfil["alvo"], "Área")
        self.assertEqual(perfil["area"], "Círculo de 6 metros")

    def test_area_e_condicoes_especiais_geram_pendencias_proprias(self) -> None:
        perfil = perfil_completo()
        perfil.update({"mira": "Especial", "detalhes_mira": "", "alvo": "Área", "area": ""})
        faltas = pendencias(perfil)
        self.assertIn("condição especial da manifestação", faltas)
        self.assertIn("dimensões e afetados da área", faltas)
        perfil["detalhes_mira"] = "Exige conhecer o nome verdadeiro."
        perfil["area"] = "Círculo de 6 metros; afeta todos dentro dele."
        faltas = pendencias(perfil)
        self.assertNotIn("condição especial da manifestação", faltas)
        self.assertNotIn("dimensões e afetados da área", faltas)

    def test_salvar_revisao_remove_mecanica_legada_e_mantem_backup_possivel(self) -> None:
        with tempfile.TemporaryDirectory() as pasta:
            caminho = Path(pasta) / "Teste.md"
            caminho.write_text(FICHA, encoding="utf-8")
            descricao = limpar_mecanicas_legadas(
                interpretar_markdown(FICHA).descricao
            )
            salvar_revisao(caminho, perfil_completo(), descricao)
            salvo = caminho.read_text(encoding="utf-8")
            self.assertNotIn("**2d6+2 de dano ígneo.**", salvo)
            self.assertEqual(interpretar_markdown(salvo).descricao, "Descrição oficial.")

    def test_executar_renderiza_perfil_sem_expor_bloco_tecnico(self) -> None:
        entrada = interpretar_markdown(aplicar_perfil(FICHA, perfil_completo()))
        entrada.descricao = limpar_mecanicas_legadas(entrada.descricao)
        embeds = criar_embeds_entrada(entrada, "feitico", "Teste")
        self.assertTrue(embeds[0].description.startswith("Descrição oficial."))
        self.assertNotIn("Tipo de Feitiço", embeds[0].description)
        self.assertEqual(embeds[0].fields[1].name, TITULO_PROPRIEDADES)
        self.assertTrue(embeds[0].fields[1].value.startswith("**Tipo de Feitiço:** `Lampejo`"))
        self.assertNotIn("GRIMORY_COMBATE", embeds[0].description)

    def test_propriedades_vem_antes_dos_campos_em_ficha_com_varios_quadros(self) -> None:
        entrada = interpretar_markdown(aplicar_perfil(FICHA, perfil_completo()))
        entrada.descricao = f"Primeiro quadro.\n{SEPARADOR_EMBEDS}\nSegundo quadro."
        embeds = criar_embeds_entrada(entrada, "feitico", "Teste")
        self.assertEqual(len(embeds), 2)
        self.assertEqual(embeds[0].fields, [])
        nomes = [campo.name for campo in embeds[1].fields]
        self.assertEqual(nomes[:2], ["Efeitos:", TITULO_PROPRIEDADES])
        self.assertIn("Categoria:", nomes[2:])

    def test_sincronizacao_em_lote_le_cada_thread_uma_unica_vez(self) -> None:
        class Canal:
            leituras = 0

            async def history(self, limit=None):
                Canal.leituras += 1
                for numero in (2, 1):
                    yield numero

        async def percorrer(historicos):
            canal = Canal()
            return [
                [item async for item in _mensagens_da_thread(canal, 10, historicos)]
                for _ in range(3)
            ]

        self.assertEqual(asyncio.run(percorrer({})), [[2, 1]] * 3)
        self.assertEqual(Canal.leituras, 1)
        self.assertEqual(asyncio.run(percorrer(None)), [[2, 1]] * 3)
        self.assertEqual(Canal.leituras, 4)

    def test_inicio_so_reenvia_feitico_que_mudou(self) -> None:
        modulo = "comandos.biblioteca.revisar_feiticos."

        class Canal:
            leituras = 0

            async def history(self, limit=None):
                Canal.leituras += 1
                yield MagicMock(id=7, embeds=[MagicMock(title="Teste")], content="")

        with tempfile.TemporaryDirectory() as pasta:
            raiz = Path(pasta)
            ficha = raiz / "feitiços" / "Duelos" / "Teste.md"
            ficha.parent.mkdir(parents=True)
            perfil = {**perfil_completo(), "estado": "completa"}
            ficha.write_text(aplicar_perfil(FICHA, perfil), encoding="utf-8")
            cliente = MagicMock()
            cliente.get_channel.return_value = Canal()
            publicar = AsyncMock()

            def ligar_bot():
                return asyncio.run(sincronizar_feiticos_completos(cliente))

            with (
                patch(modulo + "PASTA_FEITICOS", raiz / "feitiços"),
                patch(modulo + "ARQUIVO_PUBLICADOS", raiz / "publicados.json"),
                patch(modulo + "arquivos_categoria", return_value=[ficha]),
                patch(modulo + "destino_revisao", return_value=(10, "Duelos")),
                patch(modulo + "publicar_ou_atualizar_ficha", publicar),
            ):
                self.assertEqual(ligar_bot(), ["Teste"])
                self.assertEqual(ligar_bot(), [])
                self.assertEqual(publicar.await_count, 1)
                self.assertEqual(Canal.leituras, 1)

                salvar_revisao(ficha, perfil, "Descrição nova.")
                publicar.side_effect = ErroPublicacaoFicha("fora do ar")
                self.assertEqual(ligar_bot(), [])
                publicar.side_effect = None
                self.assertEqual(ligar_bot(), ["Teste"])
                self.assertEqual(ligar_bot(), [])


if __name__ == "__main__":
    unittest.main()
