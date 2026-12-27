import asyncio
import io
import os
from datetime import datetime

import discord
from discord.ext import commands, tasks

from utils.geral.backup import (
    FUSO_BRASILIA,
    EstadoBackup,
    backup_pendente,
    carregar_estado,
    criar_copia,
    diminuiu_muito,
    salvar_estado,
)


SERVIDOR_BACKUP_ID = 935603393710424084
CANAL_BACKUP_ID = 1586881578108461136


def problema_no_canal(canal) -> str:
    """Explica por que o canal não pode receber as fichas, ou devolve vazio."""
    if not isinstance(canal, discord.TextChannel):
        return "o destino não é um canal de texto"
    if canal.guild.id != SERVIDOR_BACKUP_ID:
        return "o canal é de outro servidor"
    if canal.permissions_for(canal.guild.default_role).view_channel:
        return "canal público: @everyone consegue ver, e a cópia tem dados dos jogadores"
    bot = canal.permissions_for(canal.guild.me)
    if not (bot.view_channel and bot.send_messages and bot.attach_files):
        return "o bot precisa poder ver o canal, enviar mensagens e anexar arquivos"
    return ""


class Backup(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        # No PC a biblioteca pode estar velha: quem envia é só a hospedagem.
        if os.name != "nt":
            self.verificar.start()

    async def cog_unload(self) -> None:
        self.verificar.cancel()

    @tasks.loop(minutes=30)
    async def verificar(self) -> None:
        try:
            agora = datetime.now(FUSO_BRASILIA)
            if backup_pendente(carregar_estado(), agora):
                await self.enviar(agora)
        except Exception as erro:
            # Um erro não pode parar a rotina: ela tenta de novo em 30 minutos.
            print(f"Backup diário não enviado: {type(erro).__name__}: {erro}")

    @verificar.before_loop
    async def esperar_bot(self) -> None:
        await self.bot.wait_until_ready()

    async def enviar(self, agora: datetime) -> None:
        # Busca de novo a cada envio, para enxergar permissões que mudaram.
        canal = await self.bot.fetch_channel(CANAL_BACKUP_ID)
        problema = problema_no_canal(canal)
        if problema:
            raise RuntimeError(problema)

        copia = await asyncio.to_thread(criar_copia)
        if not copia.fichas:
            raise RuntimeError("nenhuma ficha foi encontrada na biblioteca")
        if len(copia.conteudo) > canal.guild.filesize_limit:
            raise RuntimeError("a cópia passou do limite de anexo do servidor")

        texto = (
            f"**Backup da biblioteca — {agora:%d/%m/%Y %H:%M}**\n"
            f"{copia.arquivos} arquivos, com {copia.fichas} fichas "
            f"({len(copia.conteudo) / 1024:.0f} KB). Não inclui imagens."
        )
        anterior = carregar_estado().arquivos
        if diminuiu_muito(anterior, copia.arquivos):
            texto += (
                f"\n⚠️ O backup anterior tinha {anterior} arquivos. "
                "Confira se algo sumiu e guarde a cópia antiga."
            )
        await canal.send(
            texto,
            file=discord.File(
                io.BytesIO(copia.conteudo),
                filename=f"biblioteca-{agora:%Y-%m-%d}.zip",
            ),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        salvar_estado(EstadoBackup(agora.date().isoformat(), copia.arquivos))
        print(f"Backup diário enviado: {copia.arquivos} arquivos.")
