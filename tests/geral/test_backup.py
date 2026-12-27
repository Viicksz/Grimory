import io
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from comandos.geral import backup as comando
from utils.geral.backup import (
    FUSO_BRASILIA,
    CopiaBiblioteca,
    EstadoBackup,
    backup_pendente,
    carregar_estado,
    criar_copia,
    diminuiu_muito,
    salvar_estado,
)


class CopiaTests(unittest.TestCase):
    def test_copia_textos_com_acentos_e_deixa_imagens_de_fora(self):
        with tempfile.TemporaryDirectory() as pasta:
            raiz = Path(pasta)
            for nome in (
                "fichas/Grifinória/Thomás.md",
                "fichas/configurações/Casa.md",
                "fichas/imagens/foto.png",
                "taça das casas/Taça.md",
                "combates/a.tmp",
                ".env",
            ):
                caminho = raiz / nome
                caminho.parent.mkdir(parents=True, exist_ok=True)
                caminho.write_text("ação", encoding="utf-8")
            copia = criar_copia(raiz)
        with zipfile.ZipFile(io.BytesIO(copia.conteudo)) as pacote:
            self.assertIsNone(pacote.testzip())
            self.assertEqual(
                set(pacote.namelist()),
                {
                    "biblioteca/fichas/Grifinória/Thomás.md",
                    "biblioteca/fichas/configurações/Casa.md",
                    "biblioteca/taça das casas/Taça.md",
                },
            )
            self.assertEqual({item.create_system for item in pacote.infolist()}, {3})
        self.assertEqual((copia.arquivos, copia.fichas), (3, 1))


class AgendaTests(unittest.TestCase):
    def test_envia_uma_vez_por_dia_e_recupera_dia_perdido(self):
        def em(dia, hora):
            return datetime(2026, 12, dia, hora, 10, tzinfo=FUSO_BRASILIA)

        self.assertTrue(backup_pendente(EstadoBackup(), em(27, 1)))
        feito = EstadoBackup("2026-12-27", 700)
        self.assertFalse(backup_pendente(feito, em(27, 23)))
        self.assertFalse(backup_pendente(feito, em(28, 3)))
        self.assertTrue(backup_pendente(feito, em(28, 4)))
        self.assertTrue(backup_pendente(feito, em(30, 15)))

    def test_estado_vai_e_volta_e_arquivo_invalido_nao_quebra(self):
        with tempfile.TemporaryDirectory() as pasta:
            caminho = Path(pasta) / "novo" / "estado.json"
            self.assertEqual(carregar_estado(caminho), EstadoBackup())
            salvar_estado(EstadoBackup("2026-12-27", 700), caminho)
            self.assertEqual(carregar_estado(caminho), EstadoBackup("2026-12-27", 700))
            caminho.write_text("[]", encoding="utf-8")
            self.assertEqual(carregar_estado(caminho), EstadoBackup())

    def test_avisa_quando_somem_muitos_arquivos(self):
        self.assertTrue(diminuiu_muito(700, 14))
        self.assertFalse(diminuiu_muito(700, 699))
        self.assertFalse(diminuiu_muito(0, 700))


class EnvioTests(unittest.IsolatedAsyncioTestCase):
    def montar(self, publico=False, anexa=True, servidor=comando.SERVIDOR_BACKUP_ID):
        canal = MagicMock(spec=discord.TextChannel)
        canal.guild = SimpleNamespace(
            id=servidor, default_role=object(), me=object(), filesize_limit=10_000_000
        )
        canal.permissions_for.side_effect = lambda alvo: SimpleNamespace(
            view_channel=publico or alvo is canal.guild.me,
            send_messages=True,
            attach_files=anexa,
        )
        canal.send = AsyncMock()
        bot = MagicMock()
        bot.fetch_channel = AsyncMock(return_value=canal)
        return canal, comando.Backup(bot)

    async def enviar(self, cog, copia, anterior=EstadoBackup()):
        with (
            patch.object(comando, "criar_copia", return_value=copia),
            patch.object(comando, "carregar_estado", return_value=anterior),
            patch.object(comando, "salvar_estado") as salvar,
        ):
            try:
                await cog.enviar(datetime(2026, 12, 28, 4, tzinfo=FUSO_BRASILIA))
            finally:
                self.salvar = salvar

    async def test_envia_no_canal_privado_e_registra_o_dia(self):
        canal, cog = self.montar()
        await self.enviar(cog, CopiaBiblioteca(b"zip", 700, 50))
        canal.send.assert_awaited_once()
        self.assertEqual(canal.send.await_args.kwargs["file"].filename, "biblioteca-2026-12-28.zip")
        self.assertNotIn("⚠️", canal.send.await_args.args[0])
        self.salvar.assert_called_once_with(EstadoBackup("2026-12-28", 700))

    async def test_recusa_canal_ou_copia_inadequados(self):
        boa = CopiaBiblioteca(b"zip", 700, 50)
        casos = (
            ("canal público", {"publico": True}, boa),
            ("outro servidor", {"servidor": 1}, boa),
            ("anexar arquivos", {"anexa": False}, boa),
            ("nenhuma ficha", {}, CopiaBiblioteca(b"", 0, 0)),
            ("limite de anexo", {}, CopiaBiblioteca(b"x" * 10_000_001, 700, 50)),
        )
        for motivo, opcoes, copia in casos:
            with self.subTest(motivo=motivo):
                canal, cog = self.montar(**opcoes)
                with self.assertRaisesRegex(RuntimeError, motivo):
                    await self.enviar(cog, copia)
                canal.send.assert_not_awaited()
                self.salvar.assert_not_called()

    async def test_mostra_alerta_quando_a_biblioteca_encolhe(self):
        canal, cog = self.montar()
        await self.enviar(cog, CopiaBiblioteca(b"zip", 100, 5), EstadoBackup("2026-12-27", 700))
        self.assertIn("⚠️", canal.send.await_args.args[0])

    async def test_falha_no_envio_nao_marca_o_dia_nem_para_a_rotina(self):
        canal, cog = self.montar()
        canal.send.side_effect = RuntimeError("sem conexão")
        with (
            patch.object(comando, "criar_copia", return_value=CopiaBiblioteca(b"zip", 700, 50)),
            patch.object(comando, "carregar_estado", return_value=EstadoBackup()),
            patch.object(comando, "salvar_estado") as salvar,
            patch("builtins.print") as aviso,
        ):
            await cog.verificar.coro(cog)
        salvar.assert_not_called()
        aviso.assert_called_once()


if __name__ == "__main__":
    unittest.main()
