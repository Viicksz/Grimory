import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import comandos.biblioteca.revisar_feiticos as revisar
import comandos.jogo.combate as combate
from comandos.biblioteca.executar import ItemIndice
from utils.fichas.fichas import FichaPersonagem
from utils.geral.biblioteca import EntradaBiblioteca
from utils.jogo.feiticos_combate import (
    aplicar_perfil,
    descricao_publica,
    efeitos_publicos,
    extrair_perfil,
    normalizar_perfil,
    pendencias,
)
from utils.jogo.leitura_feiticos import indicio_de_varios_usos, ler_mecanicas, ler_usos
from utils.jogo.usos_feiticos import entrada_do_uso, nome_base, usos_do_feitico

UEDIOSI = (
    "O conjurador lança um objeto em um lampejo.\n"
    "**CD Base: Objetos pequenos, como livro, causam 1d6 de dano concussivo.**\n"
    "**+2 CD: Objetos médios, como panela, causam 2d6 de dano concussivo.**"
)
TABELA = "1º Ano: 12+\n+18y: 6+"
OFENSIVO = "Causa 4d8+6 de dano elétrico quando usado ofensivamente."
REVELAR = "Enquanto a luz durar, objetos escondidos ficam visíveis."


def entrada(descricao: str = UEDIOSI, perfil=None) -> EntradaBiblioteca:
    campos = {"Dificuldade por ano": TABELA, "Categoria": "Duelos"}
    return EntradaBiblioteca("Uediósi", descricao, campos, perfil)


def verdimillious():
    return normalizar_perfil({
        "mira": "Lampejo", "tipos": ["Dano", "Utilidade"], "dano": {"inicial": "4d8+6"},
        "usos": [
            {"nome": "Ofensivo", "cd": "", "texto": OFENSIVO},
            {"nome": "Revelar", "cd": "14", "texto": REVELAR},
        ],
    })


class LeituraUsosTests(unittest.TestCase):
    def test_le_uma_opcao_por_linha_de_cd(self) -> None:
        usos = ler_usos(UEDIOSI)
        self.assertEqual([uso["nome"] for uso in usos], ["Objetos pequenos", "Objetos médios"])
        self.assertEqual([uso["cd"] for uso in usos], ["", "+2"])
        tabela = "» **CD:12** Desconjura copos: velas.\n» **CD: 14** Desconjura móveis."
        self.assertEqual([uso["cd"] for uso in ler_usos(tabela)], ["12", "14"])

    def test_lista_so_com_aumentos_ganha_o_uso_comum(self) -> None:
        usos = ler_usos("**+2 CD → Objetos grandes (ex: fogão)**\n**+4 CD → Objetos enormes (ex: carro)**")
        self.assertEqual(
            [(uso["nome"], uso["cd"]) for uso in usos],
            [("Uso comum", ""), ("Objetos grandes", "+2"), ("Objetos enormes", "+4")],
        )

    def test_regra_comum_com_cd_nao_vira_uso(self) -> None:
        self.assertEqual(ler_usos("**Quando conjurado como reação a CD aumenta em +4.**"), [])
        self.assertEqual(ler_usos("**CD 14: única linha.**"), [])

    def test_indicio_e_contra_feitico_escritos_na_ficha(self) -> None:
        self.assertIn("ofensivamente", indicio_de_varios_usos(f"**{OFENSIVO}**"))
        self.assertEqual(indicio_de_varios_usos("**Quando usado como reação, desvia.**"), "")
        perfil, _ = ler_mecanicas("**O efeito pode ser encerrado por Finite Incantatem.**")
        self.assertEqual(perfil["contramagia"], ["Finite Encantatem"])
        perfil, _ = ler_mecanicas("**Contra-feitiço: Reduccio.**")
        self.assertEqual(perfil["contramagia"], ["Reduccio"])


class EntradaDoUsoTests(unittest.TestCase):
    def test_ficha_sem_revisao(self) -> None:
        original = entrada()
        uso = entrada_do_uso(original, "Objetos médios")
        self.assertEqual(uso.perfil_combate["dano"]["inicial"], "2d6")
        self.assertEqual(uso.perfil_combate["mira"], "Lampejo")
        self.assertEqual(uso.campos["Dificuldade por ano"], "1º Ano: 14+\n+18y: 8+")
        self.assertNotIn("1d6", uso.descricao)
        self.assertEqual(usos_do_feitico(uso), [])
        self.assertEqual(original.campos["Dificuldade por ano"], TABELA)
        self.assertIsNone(entrada_do_uso(original, "Outro"))

    def test_cada_uso_revisado_troca_so_o_que_faz(self) -> None:
        ficha = entrada(f"Luz verde.\n**{OFENSIVO}**", verdimillious())
        ofensivo = entrada_do_uso(ficha, "Ofensivo").perfil_combate
        self.assertEqual((ofensivo["tipos"], ofensivo["dano"]["inicial"]), (["Dano"], "4d8+6"))
        revelar = entrada_do_uso(ficha, "Revelar")
        self.assertEqual(revelar.perfil_combate["tipos"], ["Utilidade"])
        self.assertEqual(revelar.perfil_combate["dano"]["inicial"], "")
        self.assertEqual(revelar.perfil_combate["mira"], "Lampejo")
        self.assertIn("1º Ano: 14+", revelar.campos["Dificuldade por ano"])
        self.assertIn(REVELAR, revelar.descricao)
        self.assertNotIn("4d8+6", revelar.descricao)

    def test_ficha_publicada_mostra_o_uso_uma_vez(self) -> None:
        texto = "\n".join(efeitos_publicos(f"Luz verde.\n**{OFENSIVO}**", verdimillious()))
        self.assertEqual(texto.count("4d8+6"), 1)
        self.assertIn(f"**Revelar (CD 14):** `{REVELAR}`", texto)

    def test_valores_nao_sao_cobrados_quando_ha_usos(self) -> None:
        self.assertNotIn("dano", pendencias({"tipos": ["Dano"], "usos": ler_usos(UEDIOSI)}))
        self.assertIn("dano", pendencias({"tipos": ["Dano"]}))


class CombateComUsosTests(unittest.IsolatedAsyncioTestCase):
    async def test_escolhe_o_uso_antes_de_lancar(self) -> None:
        item = ItemIndice("Uediósi", entrada(), "feitico")
        ficha = FichaPersonagem.__new__(FichaPersonagem)
        ficha.ano, ficha.aptidoes = "1º Ano", {"Duelos": 3}
        participante = SimpleNamespace(nome="Ana")
        cog = SimpleNamespace(
            localizar=lambda _: (SimpleNamespace(participante=lambda _: participante), None)
        )
        interacao = SimpleNamespace(response=AsyncMock())
        with (
            patch.object(combate, "_ficha_participante", return_value=ficha),
            patch.object(combate, "carregar_todos_feiticos", return_value=[item]),
        ):
            await combate._abrir_execucao_feitico(interacao, cog, 1, "c", "a", item)
            escolha = interacao.response.edit_message.await_args.kwargs
            self.assertIn("**Objetos médios** (CD 14)", escolha["embed"].description)
            escolha["view"].seletor._values = ["1"]
            with patch.object(combate, "ExecutarAtaqueView") as executar:
                await escolha["view"].selecionar(interacao)
            dados = executar.call_args.kwargs
            self.assertEqual((dados["cd"], dados["dano"], dados["lampejo"]), (14, "2d6", True))
            achado = combate._encontrar_feitico_combate(dados["nome"])
            self.assertEqual(achado.entrada.perfil_combate["dano"]["inicial"], "2d6")
            self.assertEqual(nome_base(achado.nome), "Uediósi")
            self.assertIsNone(combate._encontrar_feitico_combate("Uediósi — Nada"))


class RevisaoTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name) / "feitiços"
        (self.pasta / "Duelos").mkdir(parents=True)
        for nome, valor in (
            ("PASTA_FEITICOS", self.pasta),
            ("ARQUIVO_RASCUNHOS", Path(pasta.name) / "rascunhos.json"),
            ("PASTA_BACKUPS", Path(pasta.name) / "backups"),
        ):
            troca = patch.object(revisar, nome, valor)
            troca.start()
            self.addCleanup(troca.stop)

    def ficha(self, nome: str, descricao: str = "Texto.", perfil=None) -> Path:
        arquivo = self.pasta / "Duelos" / f"{nome}.md"
        conteudo = f"# {nome}\n\nCategoria:\nDuelos\n\nDescrição:\n{descricao}\n\nDificuldade por ano:\n{TABELA}\n"
        arquivo.write_text(aplicar_perfil(conteudo, perfil) if perfil else conteudo, encoding="utf-8")
        return arquivo

    def perfil(self, arquivo: Path) -> dict:
        return extrair_perfil(arquivo.read_text(encoding="utf-8"))

    def test_contra_feitico_nao_revisado_nao_some_ao_ligar(self) -> None:
        alvo = self.ficha("Raio", perfil={"contramagia": ["Finite Encantatem", "Apagado"]})
        finite = self.ficha("Finite Encantatem")
        revisar.reconciliar_vinculos_contrafeitico()
        self.assertEqual(self.perfil(alvo)["contramagia"], ["Finite Encantatem"])
        self.assertEqual(revisar.reconciliar_vinculos_contrafeitico(), 0)
        sessao = revisar.SessaoFeitico.carregar(finite, "Duelos")
        self.assertEqual(sessao.perfil["contra_feitico"]["feiticos"], ["Raio"])
        self.ficha("Finite Encantatem", perfil={"mira": "Lampejo"})
        revisar.reconciliar_vinculos_contrafeitico()
        self.assertEqual(self.perfil(finite)["contra_feitico"]["feiticos"], ["Raio"])
        self.assertEqual(self.perfil(alvo)["contramagia"], ["Finite Encantatem"])

    async def test_cadastra_edita_e_remove_um_uso(self) -> None:
        sessao = revisar.SessaoFeitico.carregar(self.ficha("Verdi", f"Luz.\n**{OFENSIVO}**"), "Duelos")
        interacao = SimpleNamespace(response=AsyncMock())
        view = revisar.UsosView(1, sessao)
        view.nova_frase._values = ["0"]
        await view.usar_frase(interacao)
        modal = interacao.response.send_modal.await_args.args[0]
        self.assertEqual(modal.texto.default, OFENSIVO)

        async def enviar(nome, cd, texto, **opcoes):
            modal = revisar.UsoModal(1, sessao, **opcoes)
            modal.nome._value, modal.cd._value, modal.texto._value = nome, cd, texto
            await modal.on_submit(interacao)

        await enviar("Ofensivo", "", OFENSIVO)
        await enviar("ofensivo", "", REVELAR)
        await enviar("Revelar", "dois", REVELAR)
        self.assertEqual(len(sessao.perfil["usos"]), 1)
        self.assertEqual(interacao.response.send_message.await_count, 2)
        embed = interacao.response.edit_message.await_args.kwargs["embeds"][0]
        self.assertIn("dano 4d8+6 elétrico", embed.fields[0].value)
        await enviar("Ofensivo", "+ 2", OFENSIVO.replace("4d8", "5d8"), indice=0)
        self.assertEqual(sessao.perfil["usos"][0]["cd"], "+2")
        self.assertIn("5d8+6", sessao.descricao)
        self.assertNotIn("4d8+6", sessao.descricao)
        view = revisar.UsosView(1, sessao)
        self.assertFalse(hasattr(view, "nova_frase"))
        view.remover._values = ["0"]
        await view.remover_uso(interacao)
        self.assertEqual(sessao.perfil["usos"], [])


class ReductoTests(unittest.TestCase):
    """Caso real: um uso sumia da ficha quando a descrição já trazia a mesma frase."""

    ALVOS = "caso se trate de uma armadura, amuleto ou arma (incluindo varinhas)"
    OBJETOS = f"O objeto atingido perde 1 Ponto de Vida e reduz em -2 a sua eficácia, {ALVOS}"
    PORTADOR = (
        "Quando lançado contra roupas, acessórios ou armas, causa 1d4+2 de dano concussivo ao portador"
    )
    REGRA = f"Reduz em -2 a eficácia do objeto atingido, {ALVOS}"
    ANTIGA = (
        "Quando lançado contra roupas, acessórios ou armas, causa 1d4+2 de dano ao portador e "
        f"reduz em -2 a eficácia do objeto atingido, {ALVOS}."
    )

    def _perfil(self, **campos):
        return normalizar_perfil({
            "usos": [
                {"nome": "Danificar Objetos", "cd": "", "texto": self.OBJETOS},
                {"nome": "Dano ao Portador", "cd": "", "texto": self.PORTADOR},
            ],
            "efeito_combate": {"condicao": "", "regra": self.REGRA},
            "dano": {"inicial": "1d4+2", "tipo_inicial": "concussivo"},
            **campos,
        })

    def test_todo_uso_aparece_e_a_frase_repetida_sai(self) -> None:
        esperado = [
            f"**Danificar Objetos:** `{self.OBJETOS}.`\n**Dano ao Portador:** `{self.PORTADOR}.`"
        ]
        for descricao in (
            "Impacto.",
            f"Impacto.\n*{self.ANTIGA}*",
            f"Impacto.\n*{self.OBJETOS}.*\n*{self.ANTIGA}*",
            f"Impacto.\n**{self.ANTIGA}**\n**Além do dano ao portador, o objeto atingido perde 1 Ponto de Vida.**",
        ):
            with self.subTest(descricao=descricao):
                self.assertEqual(efeitos_publicos(descricao, self._perfil()), esperado)
                self.assertEqual(descricao_publica(descricao, self._perfil()), "Impacto.")

    def test_informacao_que_nenhum_uso_tem_continua(self) -> None:
        for frase in (
            "O objeto atingido perde 2 Pontos de Vida.",
            "O objeto atingido não perde 1 Ponto de Vida.",
            "Portador e objeto atingido reduz em -2 a sua eficácia por 3 turnos.",
        ):
            with self.subTest(frase=frase):
                self.assertIn(f"`{frase}`", efeitos_publicos(f"Impacto.\n**{frase}**", self._perfil())[0])
                self.assertIn(frase, descricao_publica(f"Impacto.\n*{frase}*", self._perfil()))

    def test_nome_do_uso_aparece_mesmo_quando_comeca_a_frase(self) -> None:
        perfil = {"usos": [{"nome": "Reduz", "cd": "", "texto": "Reduz a eficácia."}]}
        self.assertEqual(efeitos_publicos("", perfil), ["**Reduz:** `Reduz a eficácia.`"])

    def test_lista_de_cds_na_narracao_nao_se_repete(self) -> None:
        descricao = "Conjura coisas.\n» **CD:12** Conjura velas.\n» **CD:14** Conjura mesas."
        perfil = {"usos": [
            {"nome": "Velas", "cd": "12", "texto": "Conjura velas."},
            {"nome": "Barcos", "cd": "18", "texto": "Conjura barcos."},
        ]}
        self.assertEqual(efeitos_publicos(descricao, perfil), ["**Barcos (CD 18):** `Conjura barcos.`"])
        self.assertIn("Conjura velas.", descricao_publica(descricao, perfil))

    def test_linha_com_cd_da_ficha_nao_repete_o_uso(self) -> None:
        perfil = {"usos": [
            {"nome": "Velas", "cd": "", "texto": "Conjura velas."},
            {"nome": "Mesas", "cd": "+2", "texto": "Conjura mesas."},
        ]}
        esperado = "**Velas:** `Conjura velas.`\n**Mesas (+2 CD):** `Conjura mesas.`"
        for linha, resto in (("+2 CD → Conjura mesas.", ""), ("+4 CD → Conjura mesas.", "\n`+4 CD → Conjura mesas.`")):
            with self.subTest(linha=linha):
                self.assertEqual(
                    efeitos_publicos(f"**CD Base: Conjura velas.**\n**{linha}**", perfil), [esperado + resto]
                )

    def test_no_combate_cada_uso_traz_so_a_propria_frase(self) -> None:
        entrada = EntradaBiblioteca(
            "Reducto", f"Impacto.\n*{self.ANTIGA}*", {"Dificuldade por ano": "1º Ano: 14+"}, self._perfil()
        )
        for nome, texto, dano in (
            ("Danificar Objetos", self.OBJETOS, ""), ("Dano ao Portador", self.PORTADOR, "1d4+2"),
        ):
            with self.subTest(uso=nome):
                escolhida = entrada_do_uso(entrada, nome)
                self.assertEqual(escolhida.descricao, f"Impacto.\n**{texto}**")
                self.assertEqual(escolhida.perfil_combate["dano"]["inicial"], dano)


if __name__ == "__main__":
    unittest.main()
