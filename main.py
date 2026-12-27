import asyncio
import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

from comandos.biblioteca.adicionar import Adicionar
from comandos.geral.ajuda import Ajuda
from comandos.geral.backup import Backup
from comandos.jogo.combate import CombateCog
from comandos.geral.dados import Dados
from comandos.biblioteca.executar import Executar
from comandos.biblioteca.editar import Editar
from comandos.fichas.ficha import Ficha
from comandos.fichas.gringots import Gringots
from comandos.biblioteca.habilidades import Habilidades
from comandos.biblioteca.interagir import Interagir
from comandos.fichas.inventario import Inventario
from comandos.hogwarts.movimentacoes_taca import MovimentacoesTaca
from comandos.hogwarts.narrativa import Narrativa
from comandos.fichas.passagem_ano import PassagemAno
from comandos.biblioteca.preparar import Preparar
from comandos.jogo.quadribol import Quadribol
from comandos.biblioteca.remover import Remover
from comandos.biblioteca.revisar_feiticos import (
    RevisarFeiticos,
    reconciliar_vinculos_contrafeitico,
    sincronizar_feiticos_completos,
)
from comandos.hogwarts.taca import TacaDasCasas
from comandos.fichas.xp import XP


load_dotenv(encoding="utf-8-sig")
load_dotenv(".env.discord-webhook", encoding="utf-8-sig")
# Compatibilidade temporária com o nome usado antes, inclusive em outro PC.
load_dotenv(".env.quadribol", encoding="utf-8-sig")

TOKEN = os.getenv("GRIMORY_DISCORD_TOKEN") or os.getenv("DISCORD_TOKEN")

intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)


_COMANDOS_SINCRONIZADOS = False


@bot.event
async def on_ready():
    global _COMANDOS_SINCRONIZADOS
    # O aviso vem primeiro: o bot já responde enquanto as conferências rodam.
    print(f"{bot.user} esta online. Pasta: {os.getcwd()}")
    if _COMANDOS_SINCRONIZADOS:
        return
    # Marcado antes de começar, para uma reconexão não repetir o trabalho.
    _COMANDOS_SINCRONIZADOS = True
    try:
        await bot.tree.sync()
    except Exception:
        _COMANDOS_SINCRONIZADOS = False
        raise
    vinculos_atualizados = reconciliar_vinculos_contrafeitico()
    if vinculos_atualizados:
        print(f"Relações de contra-feitiço sincronizadas: {vinculos_atualizados}")
    atualizados = await sincronizar_feiticos_completos(bot)
    if atualizados:
        print(f"Fichas de feitiços atualizadas nas threads: {len(atualizados)}")


async def main():
    if not TOKEN:
        raise RuntimeError(
            "GRIMORY_DISCORD_TOKEN ou DISCORD_TOKEN nao foi encontrado no arquivo .env."
        )

    async with bot:
        await bot.add_cog(Adicionar(bot))
        await bot.add_cog(Ajuda(bot))
        await bot.add_cog(Backup(bot))
        await bot.add_cog(CombateCog(bot))
        await bot.add_cog(Dados(bot))
        await bot.add_cog(Executar(bot))
        await bot.add_cog(Editar(bot))
        await bot.add_cog(Ficha(bot))
        await bot.add_cog(Gringots(bot))
        await bot.add_cog(Habilidades(bot))
        await bot.add_cog(Interagir(bot))
        await bot.add_cog(Inventario(bot))
        await bot.add_cog(MovimentacoesTaca(bot))
        await bot.add_cog(Narrativa(bot))
        await bot.add_cog(PassagemAno(bot))
        await bot.add_cog(Preparar(bot))
        await bot.add_cog(Quadribol(bot))
        await bot.add_cog(Remover(bot))
        await bot.add_cog(RevisarFeiticos(bot))
        await bot.add_cog(TacaDasCasas(bot))
        await bot.add_cog(XP(bot))
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
