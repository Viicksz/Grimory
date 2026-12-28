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


if __name__ == "__main__":
    unittest.main()
