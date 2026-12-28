from __future__ import annotations

import hashlib
import json
import re
import shutil
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from comandos.biblioteca.executar import criar_embeds_entrada
from utils.geral.biblioteca import interpretar_markdown
from utils.jogo.feiticos_combate import (
    ACUMULOS,
    ALCANCES,
    ALVOS,
    ATIVACOES,
    MIRAS,
    MOMENTOS_DEFESA,
    QUEM_REAGE,
    RESPOSTAS,
    TIPOS_ACAO,
    TIPOS_COM_EFEITO,
    TIPOS_EFEITO,
    UNIDADES_DURACAO,
    descricao_publica,
    encerramento_proprio,
    extrair_perfil,
    linha_duracao,
    limpar_mecanicas_legadas,
    normalizar_perfil,
    pendencias,
    perfil_vazio,
    perguntas_sem_resposta,
    salvar_revisao,
    separar_regras,
)
from utils.jogo.leitura_feiticos import ler_mecanicas, sugerir_opcoes, sugestao_reacao
from utils.jogo.sugestao_defesas import Sugestao, analisar_ataque, eh_hostil, sugerir_defesas
from utils.jogo.usos_feiticos import entender_uso
from utils.fichas.publicacao_fichas import (
    ErroPublicacaoFicha,
    carregar_destinos_fichas,
    publicar_ou_atualizar_ficha,
)
from utils.geral.biblioteca import normalizar_rotulo


PASTA_FEITICOS = Path("biblioteca") / "feitiços"
PASTA_CONTROLE = Path("biblioteca") / "combates"
ARQUIVO_RASCUNHOS = PASTA_CONTROLE / "revisao-feiticos-rascunhos.json"
# Guarda a "impressão digital" da última versão enviada de cada feitiço, para o
# bot não reenviar ao ligar o que já está igual no Discord. Pode ser apagado.
ARQUIVO_PUBLICADOS = Path("arquivo") / "feiticos-publicados.json"
PASTA_BACKUPS = PASTA_CONTROLE / "backups" / "revisao-feiticos"
COR_REVISAO = 0x3B82F6
COR_ETAPA_COMPLETA = 0x22C55E
COR_ETAPA_PENDENTE = 0xFACC15
TEMPO_FLUXO = 30 * 60
LIMITE_SELETOR = 25


def arquivos_categoria(categoria: str) -> list[Path]:
    pasta = PASTA_FEITICOS / categoria
    return sorted(pasta.rglob("*.md"), key=lambda item: item.stem.casefold())


def classificacao_revisao(arquivo: Path) -> tuple[str, str]:
    try:
        entrada = interpretar_markdown(arquivo.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "Classificação", "Sem classificação"
    informado = entrada.campos.get("Ano de desbloqueio", "").strip()
    correspondencia = re.search(r"\b([1-7])\s*[º°]?\s*Ano\b", informado, re.IGNORECASE)
    if correspondencia:
        return "Ano", f"{correspondencia.group(1)}º Ano"
    if informado:
        return "Ano", informado
    vertente = entrada.campos.get("Vertente", "").strip()
    if vertente:
        return "Vertente", vertente
    return "Classificação", "Sem classificação"


def grupos_revisao(arquivos: list[Path]) -> list[tuple[str, str, list[Path]]]:
    grupos: dict[tuple[str, str], list[Path]] = {}
    for arquivo in arquivos:
        grupos.setdefault(classificacao_revisao(arquivo), []).append(arquivo)

    def ordem(item: tuple[tuple[str, str], list[Path]]) -> tuple[int, str]:
        tipo, rotulo = item[0]
        correspondencia = re.fullmatch(r"([1-7])º Ano", rotulo)
        return (
            int(correspondencia.group(1)) if correspondencia else 99,
            f"{tipo} {rotulo}".casefold(),
        )

    return [
        (tipo, rotulo, fichas)
        for (tipo, rotulo), fichas in sorted(grupos.items(), key=ordem)
    ]


def revisao_concluida(arquivo: Path) -> bool:
    try:
        perfil = extrair_perfil(arquivo.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return False
    return bool(
        perfil
        and perfil.get("estado") == "completa"
        and not pendencias(perfil)
    )


def proxima_ficha_pendente(sessao: SessaoFeitico) -> Path | None:
    grupos = grupos_revisao(arquivos_categoria(sessao.categoria))
    if not grupos:
        return None

    chave_atual = classificacao_revisao(sessao.arquivo)
    indice_grupo = next(
        (indice for indice, (tipo, rotulo, _) in enumerate(grupos) if (tipo, rotulo) == chave_atual),
        0,
    )
    grupos_ordenados = grupos[indice_grupo:] + grupos[:indice_grupo]

    for indice, (tipo, rotulo, arquivos) in enumerate(grupos_ordenados):
        candidatos = arquivos
        if indice == 0 and (tipo, rotulo) == chave_atual:
            try:
                indice_atual = arquivos.index(sessao.arquivo)
            except ValueError:
                indice_atual = -1
            if indice_atual >= 0:
                candidatos = arquivos[indice_atual + 1 :] + arquivos[:indice_atual]

        for arquivo in candidatos:
            if arquivo != sessao.arquivo and not revisao_concluida(arquivo):
                return arquivo
    return None


def _ler_json(caminho: Path) -> dict[str, Any]:
    if not caminho.exists():
        return {}
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dados if isinstance(dados, dict) else {}


def _salvar_json(caminho: Path, dados: dict[str, Any]) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_suffix(caminho.suffix + ".tmp")
    temporario.write_text(
        json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporario.replace(caminho)


def chave_arquivo(caminho: Path) -> str:
    return caminho.resolve().relative_to(PASTA_FEITICOS.resolve()).as_posix()


@dataclass
class SessaoFeitico:
    arquivo: Path
    categoria: str
    perfil: dict[str, Any]
    descricao: str
    lido_da_ficha: tuple[str, ...] = ()
    # Menu -> opção indicada pela ficha -> motivo.
    sugestoes: dict[str, dict[str, str]] = field(default_factory=dict)
    # Nomes da biblioteca e o que as defesas revisadas bloqueiam, lidos uma vez.
    defesas_lidas: tuple[list[str], dict[str, list[str]]] | None = None

    @classmethod
    def carregar(cls, arquivo: Path, categoria: str) -> "SessaoFeitico":
        conteudo = arquivo.read_text(encoding="utf-8")
        entrada = interpretar_markdown(conteudo)
        rascunhos = _ler_json(ARQUIVO_RASCUNHOS)
        rascunho = rascunhos.get(chave_arquivo(arquivo), {})
        if (
            isinstance(rascunho, dict)
            and normalizar_perfil(rascunho.get("perfil")) == perfil_vazio()
            and rascunho.get("descricao") == limpar_mecanicas_legadas(entrada.descricao)
        ):
            # A ficha foi só aberta, sem nenhuma escolha: não há o que retomar.
            rascunho = {}
        perfil = normalizar_perfil(
            rascunho.get("perfil") if isinstance(rascunho, dict) else None
        )
        lido: list[str] = []
        if not rascunho:
            salvo = extrair_perfil(conteudo)
            perfil, lido = (salvo, []) if salvo else ler_mecanicas(entrada.descricao)
            if not salvo:
                # Outras fichas podem já ter escolhido este feitiço como contra-feitiço.
                alvos = _referencias_contramagia().get(arquivo.stem.casefold(), [])
                perfil["contra_feitico"]["feiticos"] = alvos
                if alvos:
                    lido.append(f"anula {', '.join(alvos)}")
        descricao = (
            str(rascunho.get("descricao", ""))
            if isinstance(rascunho, dict) and rascunho.get("descricao")
            else limpar_mecanicas_legadas(entrada.descricao)
        )
        return cls(
            arquivo, categoria, perfil, descricao, tuple(lido), sugerir_opcoes(entrada.descricao)
        )

    def salvar_rascunho(self) -> None:
        dados = _ler_json(ARQUIVO_RASCUNHOS)
        dados[chave_arquivo(self.arquivo)] = {
            "perfil": self.perfil,
            "descricao": self.descricao,
        }
        _salvar_json(ARQUIVO_RASCUNHOS, dados)

    def remover_rascunho(self) -> None:
        dados = _ler_json(ARQUIVO_RASCUNHOS)
        dados.pop(chave_arquivo(self.arquivo), None)
        _salvar_json(ARQUIVO_RASCUNHOS, dados)


def criar_backup(sessao: SessaoFeitico) -> None:
    destino = PASTA_BACKUPS / chave_arquivo(sessao.arquivo)
    if destino.exists():
        return
    destino.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(sessao.arquivo, destino)


def destino_revisao(sessao: SessaoFeitico) -> tuple[int | None, str]:
    """Resolve a thread oficial correspondente à ficha revisada."""
    tipo, chave = classificacao_revisao(sessao.arquivo)
    secao = sessao.categoria
    if secao.casefold() == "dcat":
        secao = "Defesa Contra Arte das Trevas"
    if secao.casefold() == "trevas":
        secao = "Arte das Trevas"
    if tipo.casefold() == "ano":
        chave = chave
    destinos = carregar_destinos_fichas()
    return destinos.get((normalizar_rotulo(secao), normalizar_rotulo(chave))), secao


async def _mensagens_da_thread(
    canal, thread_id: int, historicos: dict[int, list[Any]] | None
):
    """Percorre a thread, lendo-a do Discord uma única vez se houver cache."""
    if historicos is None:
        async for mensagem in canal.history(limit=None):
            yield mensagem
        return
    if thread_id not in historicos:
        historicos[thread_id] = [
            mensagem async for mensagem in canal.history(limit=None)
        ]
    for mensagem in historicos[thread_id]:
        yield mensagem


def assinatura_publicacao(thread_id: int, embeds: list[discord.Embed]) -> str:
    """Resume o destino e o conteúdo visível da ficha em um texto curto."""
    conteudo = json.dumps(
        [thread_id, [embed.to_dict() for embed in embeds]],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(conteudo.encode("utf-8")).hexdigest()


def registrar_publicacao(arquivo: Path, assinatura: str) -> None:
    publicados = _ler_json(ARQUIVO_PUBLICADOS)
    publicados[chave_arquivo(arquivo)] = assinatura
    try:
        _salvar_json(ARQUIVO_PUBLICADOS, publicados)
    except OSError:
        # Sem o registro, a ficha só é conferida de novo na próxima vez.
        pass


async def sincronizar_publicacao_feitico(
    cliente,
    sessao: SessaoFeitico,
    *,
    criar_se_ausente: bool = True,
    historicos: dict[int, list[Any]] | None = None,
    somente_se_mudou: bool = False,
) -> bool:
    """Atualiza a publicação existente da ficha, ou cria-a se ainda não existir.

    ``historicos`` permite reaproveitar as mensagens já lidas de cada thread
    quando várias fichas são sincronizadas em sequência. Com
    ``somente_se_mudou``, nada é enviado se a ficha está igual à última
    versão publicada.
    """
    thread_id, _ = destino_revisao(sessao)
    if thread_id is None:
        return False
    entrada = interpretar_markdown(sessao.arquivo.read_text(encoding="utf-8"))
    entrada.descricao = sessao.descricao
    entrada.perfil_combate = normalizar_perfil(sessao.perfil)
    embeds = criar_embeds_entrada(entrada, "feitico", sessao.arquivo.stem)[:10]
    assinatura = assinatura_publicacao(thread_id, embeds)
    if (
        somente_se_mudou
        and _ler_json(ARQUIVO_PUBLICADOS).get(chave_arquivo(sessao.arquivo)) == assinatura
    ):
        return False
    canal = cliente.get_channel(thread_id) or await cliente.fetch_channel(thread_id)
    estava_arquivada = bool(getattr(canal, "archived", False))
    if estava_arquivada and hasattr(canal, "edit"):
        await canal.edit(archived=False)
    try:
        mensagem_id = 0
        if hasattr(canal, "history"):
            async for mensagem in _mensagens_da_thread(canal, thread_id, historicos):
                titulo = mensagem.embeds[0].title if mensagem.embeds else ""
                if (titulo or "").casefold() == sessao.arquivo.stem.casefold() or sessao.arquivo.stem.casefold() in (mensagem.content or "").casefold():
                    mensagem_id = mensagem.id
                    break
        if not mensagem_id and not criar_se_ausente:
            return False
        await publicar_ou_atualizar_ficha(
            cliente, thread_id, embeds, mensagem_id=mensagem_id,
            conteudo="", anexos=(),
        )
        registrar_publicacao(sessao.arquivo, assinatura)
    finally:
        if estava_arquivada and hasattr(canal, "edit"):
            await canal.edit(archived=True)
    return True


async def sincronizar_feiticos_completos(cliente) -> list[str]:
    """Publica as fichas completas que mudaram desde a última publicação."""
    atualizados: list[str] = []
    historicos: dict[int, list[Any]] = {}
    for categoria in (item.name for item in PASTA_FEITICOS.iterdir() if item.is_dir()):
        for arquivo in arquivos_categoria(categoria):
            try:
                conteudo = arquivo.read_text(encoding="utf-8")
                perfil = extrair_perfil(conteudo)
                if not perfil or perfil.get("estado") != "completa":
                    continue
                entrada = interpretar_markdown(conteudo)
                sessao = SessaoFeitico(
                    arquivo, categoria, perfil,
                    limpar_mecanicas_legadas(entrada.descricao),
                )
                if await sincronizar_publicacao_feitico(
                    cliente,
                    sessao,
                    criar_se_ausente=False,
                    historicos=historicos,
                    somente_se_mudou=True,
                ):
                    atualizados.append(arquivo.stem)
            except (OSError, ValueError, json.JSONDecodeError, discord.HTTPException, ErroPublicacaoFicha):
                continue
    return atualizados


def reconciliar_vinculos_contrafeitico() -> int:
    """Unifica relações antigas e grava os dois lados do vínculo."""
    perfis: dict[str, tuple[Path, dict[str, Any], str, str]] = {}
    for arquivo in PASTA_FEITICOS.rglob("*.md"):
        try:
            conteudo = arquivo.read_text(encoding="utf-8")
            perfil = extrair_perfil(conteudo)
            if not perfil:
                continue
            entrada = interpretar_markdown(conteudo)
            perfis[arquivo.stem.casefold()] = (
                arquivo,
                perfil,
                arquivo.stem,
                limpar_mecanicas_legadas(entrada.descricao),
            )
        except (OSError, ValueError, json.JSONDecodeError):
            continue

    relacoes: set[tuple[str, str]] = set()
    for chave, (_, perfil, nome, _) in perfis.items():
        for contra_nome in _nomes_contramagia(perfil, "propria"):
            contra = perfis.get(contra_nome.casefold())
            if contra:
                relacoes.add((chave, contra[2].casefold()))
        for alvo_nome in _nomes_contramagia(perfil, "alvos"):
            alvo = perfis.get(alvo_nome.casefold())
            if alvo:
                relacoes.add((alvo_nome.casefold(), chave))

    # Um vínculo com feitiço ainda não revisado só existe deste lado: não pode sumir.
    sem_revisao = {
        arquivo.stem.casefold()
        for arquivo in PASTA_FEITICOS.rglob("*.md")
        if arquivo.stem.casefold() not in perfis
    }

    def so_deste_lado(perfil: dict[str, Any], destino: str) -> list[str]:
        return [
            nome for nome in _nomes_contramagia(perfil, destino) if nome.casefold() in sem_revisao
        ]

    atualizados = 0
    for chave, (arquivo, perfil, nome, descricao) in perfis.items():
        contras = sorted(
            [perfis[contra][2] for alvo, contra in relacoes if alvo == chave]
            + so_deste_lado(perfil, "propria"),
            key=str.casefold,
        )
        alvos = sorted(
            [perfis[alvo][2] for alvo, contra in relacoes if contra == chave]
            + so_deste_lado(perfil, "alvos"),
            key=str.casefold,
        )
        contra = perfil.setdefault("contra_feitico", {})
        if perfil.get("contramagia", []) == contras and contra.get("feiticos", []) == alvos:
            continue
        entrada = SessaoFeitico(
            arquivo, arquivo.relative_to(PASTA_FEITICOS).parts[0], perfil, descricao
        )
        criar_backup(entrada)
        perfil["contramagia"] = contras
        contra["feiticos"] = alvos
        perfil = normalizar_perfil(perfil)
        salvar_revisao(arquivo, perfil, descricao)
        atualizados += 1
    return atualizados


async def sincronizar_vinculos_contrafeitico(
    cliente, sessao_atual: SessaoFeitico, perfil_anterior: dict[str, Any]
) -> None:
    """Mantém sincronizados os dois lados do vínculo entre contra-feitiços."""
    anterior = normalizar_perfil(perfil_anterior)
    atual = normalizar_perfil(sessao_atual.perfil)
    contra_anterior = set(_nomes_contramagia(anterior, "propria"))
    contra_atual = set(_nomes_contramagia(atual, "propria"))
    contra_atual_normalizados = {nome.casefold() for nome in contra_atual}
    alvos_anteriores = set(_nomes_contramagia(anterior, "alvos"))
    alvos_atuais = set(_nomes_contramagia(atual, "alvos"))
    alvos_atuais_normalizados = {nome.casefold() for nome in alvos_atuais}
    nome_atual = sessao_atual.arquivo.stem

    arquivos_por_nome = {
        arquivo.stem.casefold(): arquivo for arquivo in PASTA_FEITICOS.rglob("*.md")
    }

    async def atualizar_perfil_relacionado(arquivo: Path, alterar) -> None:
        try:
            conteudo = arquivo.read_text(encoding="utf-8")
            perfil = extrair_perfil(conteudo)
            if not perfil:
                return
            entrada = interpretar_markdown(conteudo)
            categoria = arquivo.relative_to(PASTA_FEITICOS).parts[0]
            sessao = SessaoFeitico(
                arquivo, categoria, perfil, limpar_mecanicas_legadas(entrada.descricao)
            )
            if not alterar(perfil):
                return
            criar_backup(sessao)
            salvar_revisao(arquivo, perfil, sessao.descricao)
            if perfil.get("estado") == "completa":
                sessao.perfil = perfil
                await sincronizar_publicacao_feitico(
                    cliente, sessao, criar_se_ausente=False
                )
        except (OSError, ValueError, json.JSONDecodeError, discord.HTTPException, ErroPublicacaoFicha):
            return

    # Alterar a lista de contra-feitiços deste feitiço atualiza os feitiços
    # escolhidos: eles passam a registrar que anulam este feitiço.
    if contra_anterior != contra_atual:
        for nome in contra_anterior | contra_atual:
            arquivo = arquivos_por_nome.get(nome.casefold())
            if not arquivo or arquivo.resolve() == sessao_atual.arquivo.resolve():
                continue

            def atualizar_alvos(perfil, nome=nome):
                contra = perfil.setdefault("contra_feitico", {})
                existentes = _nomes_contramagia(perfil, "alvos")
                atualizados = [item for item in existentes if item.casefold() != nome_atual.casefold()]
                if nome.casefold() in contra_atual_normalizados:
                    atualizados.append(nome_atual)
                atualizados = list(dict.fromkeys(atualizados))
                if atualizados == existentes:
                    return False
                contra["feiticos"] = atualizados
                return True

            await atualizar_perfil_relacionado(arquivo, atualizar_alvos)

    # Alterar a lista de feitiços anulados por este atualiza, por sua vez,
    # a lista de contra-feitiços dos feitiços escolhidos.
    if alvos_anteriores != alvos_atuais:
        for nome in alvos_anteriores | alvos_atuais:
            arquivo = arquivos_por_nome.get(nome.casefold())
            if not arquivo or arquivo.resolve() == sessao_atual.arquivo.resolve():
                continue

            def atualizar_contramagia(perfil):
                existentes = _nomes_contramagia(perfil, "propria")
                atualizados = [item for item in existentes if item.casefold() != nome_atual.casefold()]
                if nome.casefold() in alvos_atuais_normalizados:
                    atualizados.append(nome_atual)
                atualizados = list(dict.fromkeys(atualizados))
                if atualizados == existentes:
                    return False
                perfil["contramagia"] = atualizados
                perfil.update(normalizar_perfil(perfil))
                return True

            await atualizar_perfil_relacionado(arquivo, atualizar_contramagia)


def embed_painel(titulo: str, descricao: str = "") -> discord.Embed:
    return discord.Embed(title=titulo, description=descricao, color=COR_REVISAO)


class ViewPrivada(discord.ui.View):
    def __init__(self, usuario_id: int):
        super().__init__(timeout=TEMPO_FLUXO)
        self.usuario_id = usuario_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.usuario_id:
            return True
        await interaction.response.send_message(
            "Somente quem iniciou esta revisão pode usar os controles.", ephemeral=True
        )
        return False

    async def on_error(self, interaction, error, item):
        traceback.print_exception(type(error), error, error.__traceback__)
        mensagem = "Não consegui avançar esta etapa. A revisão foi mantida como rascunho."
        if interaction.response.is_done():
            await interaction.followup.send(mensagem, ephemeral=True)
        else:
            await interaction.response.send_message(mensagem, ephemeral=True)


class CategoriasRevisaoView(ViewPrivada):
    def __init__(self, usuario_id: int):
        super().__init__(usuario_id)
        categorias = sorted(
            [item.name for item in PASTA_FEITICOS.iterdir() if item.is_dir()],
            key=str.casefold,
        )
        seletor = discord.ui.Select(
            placeholder="Escolha a categoria",
            options=[
                discord.SelectOption(
                    label=categoria,
                    value=categoria,
                    description=self._progresso(categoria),
                )
                for categoria in categorias[:25]
            ],
        )
        seletor.callback = self.selecionar
        self.seletor = seletor
        self.add_item(seletor)

    @staticmethod
    def _progresso(categoria: str) -> str:
        arquivos = arquivos_categoria(categoria)
        completos = 0
        for arquivo in arquivos:
            if revisao_concluida(arquivo):
                completos += 1
        return f"{completos}/{len(arquivos)} revisados"

    async def selecionar(self, interaction: discord.Interaction) -> None:
        categoria = self.seletor.values[0]
        view = SelecionarFeiticoRevisaoView(self.usuario_id, categoria)
        await interaction.response.edit_message(
            content=None,
            embed=view.embed_lista(),
            view=view,
        )


class SelecionarFeiticoRevisaoView(ViewPrivada):
    def __init__(self, usuario_id: int, categoria: str, ano: int = 0, pagina: int = 0):
        super().__init__(usuario_id)
        self.categoria = categoria
        self.anos = grupos_revisao(arquivos_categoria(categoria))
        self.ano = max(0, min(ano, len(self.anos) - 1))
        self.tipo_grupo, self.rotulo_ano, arquivos_ano = self.anos[self.ano]
        self.paginas = [
            arquivos_ano[indice : indice + LIMITE_SELETOR]
            for indice in range(0, len(arquivos_ano), LIMITE_SELETOR)
        ] or [[]]
        self.pagina = max(0, min(pagina, len(self.paginas) - 1))
        self.arquivos = self.paginas[self.pagina]
        anos = discord.ui.Select(
            placeholder=f"{self.tipo_grupo} — {self.rotulo_ano}"[:150],
            options=[
                discord.SelectOption(
                    label=rotulo[:100],
                    value=str(indice),
                    default=indice == self.ano,
                )
                for indice, (_, rotulo, _) in enumerate(self.anos)
            ],
            row=0,
        )
        anos.callback = self.selecionar_ano
        self.seletor_anos = anos
        self.add_item(anos)
        if self.arquivos:
            fichas = discord.ui.Select(
                placeholder="Escolha o feitiço",
                options=[
                    discord.SelectOption(
                    label=self._rotulo_ficha(arquivo)[:100],
                        value=str(indice),
                        description=self._situacao(arquivo),
                    )
                    for indice, arquivo in enumerate(self.arquivos)
                ],
                row=1,
            )
            fichas.callback = self.selecionar_ficha
            self.fichas = fichas
            self.add_item(fichas)
        if len(self.paginas) > 1:
            anterior = discord.ui.Button(
                label="Anterior",
                style=discord.ButtonStyle.secondary,
                disabled=self.pagina == 0,
                row=2,
            )
            anterior.callback = self.pagina_anterior
            self.add_item(anterior)
            proxima = discord.ui.Button(
                label="Próxima",
                style=discord.ButtonStyle.secondary,
                disabled=self.pagina == len(self.paginas) - 1,
                row=2,
            )
            proxima.callback = self.proxima_pagina
            self.add_item(proxima)
        voltar = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.secondary, row=4)
        voltar.callback = self.voltar
        self.add_item(voltar)

    @classmethod
    def na_ficha(cls, usuario_id: int, categoria: str, arquivo: Path) -> "SelecionarFeiticoRevisaoView":
        """Abre a lista no ano e na página em que a ficha está."""
        for ano, (_, _, arquivos) in enumerate(grupos_revisao(arquivos_categoria(categoria))):
            if arquivo in arquivos:
                return cls(usuario_id, categoria, ano, arquivos.index(arquivo) // LIMITE_SELETOR)
        return cls(usuario_id, categoria)

    def embed_lista(self) -> discord.Embed:
        sufixo = (
            f" — página {self.pagina + 1}/{len(self.paginas)}"
            if len(self.paginas) > 1
            else ""
        )
        lista = "\n".join(
            f"• {self._rotulo_ficha(arquivo)}" for arquivo in self.arquivos
        )
        return embed_painel(
            f"Revisar feitiços — {self.categoria} — {self.rotulo_ano}",
            f"{lista}\n\nSelecione abaixo qual feitiço deseja revisar.{sufixo}",
        )

    @staticmethod
    def _situacao(arquivo: Path) -> str:
        rascunho = chave_arquivo(arquivo) in _ler_json(ARQUIVO_RASCUNHOS)
        if revisao_concluida(arquivo):
            return "Revisão completa"
        try:
            perfil = extrair_perfil(arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            perfil = None
        if perfil and perfil.get("estado") == "completa":
            return "Revisão incompleta"
        return "Rascunho salvo" if rascunho else "Não revisado"

    @classmethod
    def _rotulo_ficha(cls, arquivo: Path) -> str:
        situacao = cls._situacao(arquivo)
        indicador = {
            "Revisão completa": "✅ ",
            "Revisão incompleta": "⚠️ ",
            "Rascunho salvo": "⚠️ ",
        }.get(situacao, "")
        return f"{indicador}{arquivo.stem}"

    async def selecionar_ano(self, interaction: discord.Interaction) -> None:
        ano = int(self.seletor_anos.values[0])
        view = SelecionarFeiticoRevisaoView(self.usuario_id, self.categoria, ano)
        await interaction.response.edit_message(
            embed=view.embed_lista(),
            view=view,
        )

    async def pagina_anterior(self, interaction: discord.Interaction) -> None:
        view = SelecionarFeiticoRevisaoView(
            self.usuario_id, self.categoria, self.ano, self.pagina - 1
        )
        await interaction.response.edit_message(embed=view.embed_lista(), view=view)

    async def proxima_pagina(self, interaction: discord.Interaction) -> None:
        view = SelecionarFeiticoRevisaoView(
            self.usuario_id, self.categoria, self.ano, self.pagina + 1
        )
        await interaction.response.edit_message(embed=view.embed_lista(), view=view)

    async def selecionar_ficha(self, interaction: discord.Interaction) -> None:
        arquivo = self.arquivos[int(self.fichas.values[0])]
        sessao = SessaoFeitico.carregar(arquivo, self.categoria)
        await interaction.response.edit_message(
            content=None,
            embeds=resumo_perfil(sessao),
            view=EditorFeiticoView(self.usuario_id, sessao),
        )

    async def voltar(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(
            content=None,
            embed=embed_painel(
                "Revisar feitiços",
                "Escolha uma categoria. O progresso é salvo por ficha.",
            ),
            view=CategoriasRevisaoView(self.usuario_id),
        )


@dataclass(frozen=True)
class Etapa:
    chave: str
    titulo: str
    ajuda: str
    pendencias: tuple[str, ...] = ()


ETAPAS = (
    Etapa(
        "lancamento",
        "Como é lançado",
        "Como a magia chega ao alvo e quanto do turno ela consome?",
        (
            "forma de mira", "tipo de ação", "ativação",
            "condição especial da manifestação", "gatilho da magia preparada",
        ),
    ),
    Etapa(
        "alvo",
        "Alcance e alvo",
        "Até onde o feitiço chega e o que ele pode atingir?",
        (
            "alcance", "tipo de alvo", "condição especial do alcance",
            "condição especial do alvo", "dimensões e afetados da área",
        ),
    ),
    Etapa(
        "efeito",
        "O que o feitiço faz",
        "Marque um ou mais tipos. Os botões para preencher dano, cura, proteção e efeito aparecem conforme os tipos.",
        (
            "tipo de efeito", "dano", "cura", "proteção", "efeito no combate",
            "se tem mais de um uso",
        ),
    ),
    Etapa(
        "reacao",
        "Quem reage e como",
        "Quem tenta resistir ao feitiço nem sempre é o alvo. Primeiro diga quem reage, "
        "depois como essa pessoa pode reagir.",
        (
            "quem reage", "resposta do alvo", "descrição da resposta especial",
            "quem reage ao feitiço",
        ),
    ),
    Etapa(
        "duracao",
        "Quanto dura e como termina",
        "Quanto tempo o efeito fica ativo, o que o encerra e o que acontece se for lançado de novo?",
        (
            "duração", "quantidade da duração",
            "duração especial ou duração dentro e fora de combate",
            "duração para combate e fora de combate",
            "interrupção ou encerramento", "acúmulo", "descrição do acúmulo especial",
        ),
    ),
    Etapa(
        "defesa",
        "Defesa e contra-feitiços",
        "O que anula ou bloqueia este feitiço, e o que ele anula? Cada linha de "
        "botões é uma pergunta; quando não houver nada, responda no botão ao lado.",
        (
            "uso como defesa", "ocasiões da defesa", "feitiços que este anula",
            "feitiços que anulam este", "defesas que bloqueiam este",
        ),
    ),
)


def indice_etapa(chave: str) -> int:
    return next(indice for indice, etapa in enumerate(ETAPAS) if etapa.chave == chave)


def faltas_da_etapa(perfil: dict[str, Any], etapa: Etapa) -> list[str]:
    return [falta for falta in pendencias(perfil) if falta in etapa.pendencias]


def primeira_etapa_pendente(perfil: dict[str, Any]) -> Etapa | None:
    return next((etapa for etapa in ETAPAS if faltas_da_etapa(perfil, etapa)), None)


def _com_detalhes(valor: Any, detalhes: Any = "") -> str:
    texto = f"**{valor or '--'}**"
    return f"{texto} — {detalhes}" if valor and detalhes else texto


def linhas_da_etapa(sessao: SessaoFeitico, chave: str) -> list[str]:
    """Mostra, em poucas linhas, o que já foi escolhido em uma etapa."""
    perfil = normalizar_perfil(sessao.perfil)
    sem_resposta = perguntas_sem_resposta(perfil)
    if chave == "lancamento":
        detalhes = perfil.get("detalhes_mira") if perfil.get("mira") == "Especial" else ""
        linhas = [
            f"Mira: {_com_detalhes(perfil.get('mira'), detalhes)}",
            f"Ação: {_com_detalhes(perfil.get('tipo_acao'))}",
            f"Ativação: {_com_detalhes(perfil.get('ativacao'))}",
        ]
        if perfil.get("ativacao") == "Preparada":
            linhas.append(f"Gatilho: {_com_detalhes(perfil.get('gatilho'))}")
        return linhas
    if chave == "alvo":
        alvo = perfil.get("alvo")
        detalhes = perfil.get("area" if alvo == "Área" else "detalhes_alvo")
        return [
            f"Alcance: {_com_detalhes(perfil.get('alcance'), perfil.get('detalhes_alcance'))}",
            f"Alvo: {_com_detalhes(alvo, detalhes)}",
        ]
    if chave == "efeito":
        linhas = [f"Tipos: {_com_detalhes(', '.join(perfil.get('tipos', [])))}"]
        if perfil["usos"]:
            linhas.append(f"Usos: **{'; '.join(uso['nome'] for uso in perfil['usos'])}**")
        else:
            linhas.append(f"Usos: **{'--' if 'usos' in sem_resposta else 'Só um'}**")
        dano = perfil.get("dano", {})
        for rotulo, valor, tipo in (
            ("Dano inicial", "inicial", "tipo_inicial"),
            ("Dano sustentado", "sustentado", "tipo_sustentado"),
        ):
            if dano.get(valor):
                linhas.append(f"{rotulo}: **{dano[valor]} {dano.get(tipo, '')}".rstrip() + "**")
        cura = perfil.get("cura", {})
        if cura.get("formula"):
            linhas.append(f"Cura: **{cura['formula']}** de {cura.get('recurso') or 'vida'}")
            if cura.get("continua"):
                linhas.append(
                    f"Cura por rodada: **{cura['continua']}**"
                    + (f" durante {cura['rodadas']} rodada(s)" if cura.get("rodadas") else "")
                )
        efeito = perfil.get("efeito_combate", {})
        if efeito.get("condicao") or efeito.get("regra"):
            partes = [parte for parte in (efeito.get("condicao"), efeito.get("regra")) if parte]
            linhas.append(f"Efeito no combate: **{' — '.join(partes)}**")
        elif set(perfil.get("tipos", [])) & TIPOS_COM_EFEITO:
            linhas.append(
                f"Efeito no combate: **{'--' if 'efeito' in sem_resposta else 'Nenhum'}**"
            )
        protecao = perfil.get("protecao", {})
        partes = [
            f"{rotulo} {protecao[campo]}".strip()
            for rotulo, campo in (("PV", "pv"), ("", "cobertura"), ("", "reducao"))
            if protecao.get(campo)
        ]
        if partes:
            linhas.append(f"Proteção: **{'; '.join(partes)}**")
        return linhas
    if chave == "reacao":
        linhas = [
            f"Quem reage: {_com_detalhes(perfil.get('quem_reage'), perfil.get('detalhes_quem_reage'))}",
            f"Como reage: {_com_detalhes(', '.join(perfil.get('respostas', [])))}",
        ]
        if perfil.get("detalhes_resposta"):
            linhas.append(f"Como funciona: **{perfil['detalhes_resposta']}**")
        elif "Especial" in perfil.get("respostas", []) and encerramento_proprio(perfil):
            linhas.append(f"Como funciona: **{perfil['encerramento']}** (texto de Como termina)")
        return linhas
    if chave == "duracao":
        duracao = linha_duracao(perfil).removeprefix("Duração: ").rstrip(".")
        if "duração" in pendencias(perfil):
            duracao = ""
        else:
            duracao = duracao or perfil.get("duracao", {}).get("unidade")
        return [
            f"Duração: {_com_detalhes(duracao)}",
            f"Como termina: {_com_detalhes(perfil.get('encerramento'))}",
            f"Se lançado de novo: {_com_detalhes(perfil.get('acumulo'), perfil.get('detalhes_acumulo') if perfil.get('acumulo') == 'Especial' else '')}",
        ]
    defesa = perfil.get("defesa", {})
    propriedades = ", ".join(defesa.get("propriedades", [])) or defesa.get("ocasioes", "")
    momento = defesa.get("momento") or "Não é defesa"
    if "momento" in sem_resposta:
        momento = ""

    def nomes(destino: str, vazio: str = "Nenhum") -> str:
        return "--" if destino in sem_resposta else (
            ", ".join(_nomes_contramagia(perfil, destino)) or vazio
        )

    return [
        f"Uso como defesa: {_com_detalhes(momento, propriedades if momento != 'Não é defesa' else '')}",
        f"Este feitiço anula: **{nomes('alvos')}**",
        f"É anulado por: **{nomes('propria')}**",
        f"É bloqueado por: **{nomes('defesas', 'Nenhuma defesa')}**",
    ]


def _resumir(texto: str, limite: int) -> str:
    return texto if len(texto) <= limite else texto[: limite - 1].rstrip() + "…"


# Menus de cada etapa que podem receber sugestões, na ordem em que aparecem.
MENUS_SUGERIDOS = {
    "lancamento": (("mira", "Mira"), ("tipo_acao", "Ação"), ("ativacao", "Ativação")),
    "alvo": (("alvo", "Alvo"),),
    "efeito": (("tipos", "Tipos"), ("usos", "Usos diferentes")),
    "reacao": (("quem_reage", "Quem reage"), ("respostas", "Como reage")),
    "duracao": (("unidade", "Duração"), ("encerramento", "Como termina")),
    "defesa": (("momento", "Uso como defesa"),),
}


def _defesas_revisadas() -> dict[str, list[str]]:
    """O que cada defesa já revisada diz bloquear, no campo "Ataques que bloqueia"."""
    escritas: dict[str, list[str]] = {}
    for arquivo in PASTA_FEITICOS.rglob("*.md"):
        try:
            perfil = extrair_perfil(arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if perfil and perfil["defesa"].get("momento") != "Não é defesa":
            escritas[arquivo.stem] = list(perfil["defesa"].get("propriedades", []))
    return escritas


def defesas_sugeridas(sessao: SessaoFeitico) -> list[Sugestao] | None:
    """Defesas cabíveis pelo que já foi escolhido; ``None`` se o feitiço não é um ataque."""
    try:
        pasta = sessao.arquivo.parent.relative_to(PASTA_FEITICOS).as_posix()
        campos = interpretar_markdown(sessao.arquivo.read_text(encoding="utf-8")).campos
    except (OSError, ValueError):
        pasta, campos = sessao.categoria, {}
    if not eh_hostil(sessao.perfil, pasta):
        return None
    ataque = analisar_ataque(
        sessao.arquivo.stem, pasta, campos.get("Grau de dificuldade", ""),
        sessao.descricao, sessao.perfil,
    )
    if sessao.defesas_lidas is None:
        # Ler a biblioteca inteira a cada clique pesaria no servidor.
        nomes = [arquivo.stem for arquivo in PASTA_FEITICOS.rglob("*.md")]
        sessao.defesas_lidas = (nomes, _defesas_revisadas())
    return sugerir_defesas(ataque, *sessao.defesas_lidas)


def linhas_defesas_sugeridas(sessao: SessaoFeitico) -> list[str]:
    if not sessao.perfil.get("tipos"):
        return ["Defesas: escolha antes o que o feitiço faz, na etapa 3."]
    sugeridas = defesas_sugeridas(sessao)
    if sugeridas is None:
        return ["Defesas: **Nenhuma** (pelos tipos marcados, ele não ataca ninguém)"]
    linhas = []
    for rotulo, certa in (("Defesas que bloqueiam", True), ("Talvez, você decide", False)):
        nomes = [item.nome for item in sugeridas if item.certa is certa]
        if nomes:
            linhas.append(f"{rotulo}: **{', '.join(nomes)}**")
    return linhas or ["Defesas: **Nenhuma** (nenhuma ficha de defesa cobre este tipo de ataque)"]


def linhas_sugestoes(sessao: SessaoFeitico, chave: str) -> list[str]:
    defesas = linhas_defesas_sugeridas(sessao) if chave == "defesa" else []
    return defesas + [
        f"{rotulo}: **{opcao}** ({motivo[0].lower()}{motivo[1:]})"
        for menu, rotulo in MENUS_SUGERIDOS.get(chave, ())
        for opcao, motivo in sessao.sugestoes.get(menu, {}).items()
    ]


def embeds_etapa(sessao: SessaoFeitico, chave: str) -> list[discord.Embed]:
    """Três cartões: em que etapa a pessoa está, o feitiço e o que já foi escolhido."""
    indice = indice_etapa(chave)
    etapa = ETAPAS[indice]
    marcas = "".join(
        "🔵" if posicao == indice
        else "🟡" if faltas_da_etapa(sessao.perfil, outra)
        else "✅"
        for posicao, outra in enumerate(ETAPAS)
    )
    cabecalho = embed_painel(
        f"Etapa {indice + 1} de {len(ETAPAS)} — {etapa.titulo}",
        f"{marcas}\n{etapa.ajuda}",
    )
    feitico = embed_painel(
        f"📖 {sessao.arquivo.stem}"[:256], _resumir(sessao.descricao, 1000) or "--"
    )
    faltas = faltas_da_etapa(sessao.perfil, etapa)
    situacao = discord.Embed(color=COR_ETAPA_PENDENTE if faltas else COR_ETAPA_COMPLETA)
    sugestoes = linhas_sugestoes(sessao, chave)
    if sugestoes:
        situacao.add_field(
            name="✨ Sugestões para esta etapa",
            value=_resumir("\n".join(sugestoes), 1024),
            inline=False,
        )
    situacao.add_field(
        name="Escolhido até agora",
        value=_resumir("\n".join(linhas_da_etapa(sessao, chave)), 1024),
        inline=False,
    )
    situacao.add_field(
        name="Situação",
        value=_resumir("🟡 Falta: " + ", ".join(faltas), 1024) if faltas else "✅ Etapa completa",
        inline=False,
    )
    situacao.set_footer(text="Cada escolha é guardada na hora. Use os botões para mudar de etapa.")
    return [cabecalho, feitico, situacao]


def resumo_perfil(sessao: SessaoFeitico, aviso: str = "") -> list[discord.Embed]:
    """Um cartão para o feitiço e um para cada etapa, dentro dos 6000 caracteres do Discord."""
    descricao = _resumir(sessao.descricao, 1000) or "--"
    if sessao.lido_da_ficha:
        lido = _resumir(", ".join(sessao.lido_da_ficha), 500)
        descricao += f"\n\n🔎 **Já preenchi com o que li na ficha, confira:** {lido}."
    embeds = [
        embed_painel(
            f"Revisão — {sessao.arquivo.stem}"[:256],
            f"{aviso}\n\n{descricao}" if aviso else descricao,
        )
    ]
    for etapa in ETAPAS:
        faltas = faltas_da_etapa(sessao.perfil, etapa)
        embeds.append(
            discord.Embed(
                title=f"{'' if faltas else '✅ '}{etapa.titulo}",
                description=_resumir("\n".join(linhas_da_etapa(sessao, etapa.chave)), 620),
                color=COR_ETAPA_PENDENTE if faltas else COR_ETAPA_COMPLETA,
            )
        )
    pendente = primeira_etapa_pendente(sessao.perfil)
    embeds[-1].set_footer(
        text=(
            "Clique em Continuar para ir à próxima etapa que falta."
            if pendente
            else "Tudo preenchido. Confira a prévia ou salve."
        )
    )
    return embeds


async def abrir_painel(interaction, usuario_id: int, sessao: SessaoFeitico, aviso: str = "") -> None:
    await interaction.response.edit_message(
        content=None,
        embeds=resumo_perfil(sessao, aviso),
        view=EditorFeiticoView(usuario_id, sessao),
    )


async def abrir_etapa(interaction, usuario_id: int, sessao: SessaoFeitico, chave: str) -> None:
    await interaction.response.edit_message(
        content=None,
        embeds=embeds_etapa(sessao, chave),
        view=VIEWS_ETAPAS[chave](usuario_id, sessao),
    )


class EditorFeiticoView(ViewPrivada):
    """Resumo da ficha, de onde se abre qualquer etapa da revisão."""

    def __init__(self, usuario_id: int, sessao: SessaoFeitico):
        super().__init__(usuario_id)
        self.sessao = sessao
        self.pendente = primeira_etapa_pendente(sessao.perfil)
        opcoes = []
        for etapa in ETAPAS:
            faltas = faltas_da_etapa(sessao.perfil, etapa)
            opcoes.append(
                discord.SelectOption(
                    label=etapa.titulo,
                    value=etapa.chave,
                    emoji=None if faltas else "✅",
                    description=_resumir("Falta: " + ", ".join(faltas), 100) if faltas else "Completa",
                )
            )
        self.seletor = discord.ui.Select(
            placeholder="Ir direto para uma etapa", options=opcoes, row=0
        )
        self.seletor.callback = self.ir_para_etapa
        self.add_item(self.seletor)
        if self.pendente:
            self._botao(
                f"Continuar: {self.pendente.titulo} ▶", self.continuar, 1, discord.ButtonStyle.primary
            )
        self._botao("Editar descrição", self.descricao, 1)
        self._botao("Ver prévia", self.previa, 2)
        self._botao(
            "Salvar e próximo", self.salvar, 2, discord.ButtonStyle.success,
            disabled=self.pendente is not None,
        )
        self._botao("Voltar à lista", self.voltar, 4)

    def _botao(self, label, callback, row, style=discord.ButtonStyle.secondary, disabled=False):
        botao = discord.ui.Button(label=label, style=style, row=row, disabled=disabled)
        botao.callback = callback
        self.add_item(botao)

    async def ir_para_etapa(self, interaction):
        await abrir_etapa(interaction, self.usuario_id, self.sessao, self.seletor.values[0])

    async def continuar(self, interaction):
        await abrir_etapa(interaction, self.usuario_id, self.sessao, self.pendente.chave)

    async def descricao(self, interaction):
        if len(self.sessao.descricao) > 4000:
            await abrir_painel(
                interaction, self.usuario_id, self.sessao,
                "⚠️ Esta descrição excede o limite do formulário do Discord e será preservada como está.",
            )
            return
        await interaction.response.send_modal(DescricaoFeiticoModal(self.usuario_id, self.sessao))

    async def previa(self, interaction):
        entrada = interpretar_markdown(self.sessao.arquivo.read_text(encoding="utf-8"))
        entrada.descricao = self.sessao.descricao
        entrada.perfil_combate = normalizar_perfil(self.sessao.perfil)
        embeds = criar_embeds_entrada(entrada, "feitico", self.sessao.arquivo.stem)
        await interaction.response.edit_message(
            content=None,
            embeds=embeds[:10],
            view=ConfirmarPreviaFeiticoView(self.usuario_id, self.sessao),
        )

    async def finalizar_revisao(self, interaction):
        if pendencias(self.sessao.perfil):
            await abrir_painel(
                interaction, self.usuario_id, self.sessao,
                "⚠️ Ainda não dá para salvar: complete as etapas que ainda não têm ✅.",
            )
            return
        await interaction.response.defer()
        perfil_anterior = extrair_perfil(self.sessao.arquivo.read_text(encoding="utf-8")) or {}
        criar_backup(self.sessao)
        self.sessao.perfil = normalizar_perfil(self.sessao.perfil)
        self.sessao.perfil["estado"] = "completa"
        self.sessao.perfil["revisado_em"] = datetime.now().isoformat(timespec="seconds")
        salvar_revisao(self.sessao.arquivo, self.sessao.perfil, self.sessao.descricao)
        self.sessao.remover_rascunho()
        nome = self.sessao.arquivo.stem
        try:
            await sincronizar_vinculos_contrafeitico(
                interaction.client, self.sessao, perfil_anterior
            )
            await sincronizar_publicacao_feitico(interaction.client, self.sessao)
        except (ErroPublicacaoFicha, discord.HTTPException):
            # A ficha local continua salva; informamos na tela para que a
            # publicação possa ser tentada novamente.
            await interaction.edit_original_response(
                embeds=resumo_perfil(
                    self.sessao,
                    f"⚠️ **{nome}** foi salvo, mas a thread oficial não respondeu. "
                    "Clique em Salvar e próximo para tentar publicar de novo.",
                ),
                view=EditorFeiticoView(self.usuario_id, self.sessao),
            )
            return
        proximo = proxima_ficha_pendente(self.sessao)
        if proximo is None:
            await interaction.edit_original_response(
                embed=embed_painel(
                    "Revisar feitiços",
                    f"✅ **{nome}** foi salvo e a categoria **{self.sessao.categoria}** "
                    "está concluída. Escolha outra categoria.",
                ),
                view=CategoriasRevisaoView(self.usuario_id),
            )
            return
        proxima_sessao = SessaoFeitico.carregar(proximo, self.sessao.categoria)
        await interaction.edit_original_response(
            embeds=resumo_perfil(
                proxima_sessao, f"✅ **{nome}** foi salvo. Agora: **{proximo.stem}**."
            ),
            view=EditorFeiticoView(self.usuario_id, proxima_sessao),
        )

    async def salvar(self, interaction):
        await self.finalizar_revisao(interaction)

    async def voltar(self, interaction):
        view = SelecionarFeiticoRevisaoView.na_ficha(
            self.usuario_id, self.sessao.categoria, self.sessao.arquivo
        )
        await interaction.response.edit_message(
            content=None, embed=view.embed_lista(), view=view
        )


class ConfirmarPreviaFeiticoView(ViewPrivada):
    def __init__(self, usuario_id, sessao):
        super().__init__(usuario_id)
        self.sessao = sessao
        confirmar = discord.ui.Button(
            label="Salvar e próximo",
            style=discord.ButtonStyle.success,
            row=3,
            disabled=bool(pendencias(sessao.perfil)),
        )
        confirmar.callback = self.confirmar
        self.add_item(confirmar)
        voltar = discord.ui.Button(label="Voltar ao resumo", style=discord.ButtonStyle.secondary, row=3)
        voltar.callback = self.voltar
        self.add_item(voltar)

    async def confirmar(self, interaction):
        editor = EditorFeiticoView(self.usuario_id, self.sessao)
        await editor.finalizar_revisao(interaction)

    async def voltar(self, interaction):
        await abrir_painel(interaction, self.usuario_id, self.sessao)


class EtapaView(ViewPrivada):
    """Base das etapas: guarda cada escolha na hora e navega entre elas."""

    chave = ""

    def __init__(self, usuario_id: int, sessao: SessaoFeitico):
        super().__init__(usuario_id)
        self.sessao = sessao
        self.montar()
        indice = indice_etapa(self.chave)
        falta = bool(faltas_da_etapa(sessao.perfil, ETAPAS[indice]))
        if indice:
            self._botao("◀ Anterior", self.anterior, 4)
        if indice + 1 < len(ETAPAS):
            self._botao(
                "Próxima ▶", self.proxima, 4, discord.ButtonStyle.primary, disabled=falta
            )
        if falta or indice + 1 < len(ETAPAS):
            self._botao("Ver resumo", self.resumo, 4)
        else:
            self._botao("Concluir e ver resumo ▶", self.resumo, 4, discord.ButtonStyle.primary)

    def montar(self) -> None:
        raise NotImplementedError

    def _select(
        self, placeholder, valores, atuais, row, callback, *, varios=False, rotulos=None, menu=""
    ):
        sugeridas = self.sessao.sugestoes.get(menu, {})
        if isinstance(atuais, str):
            atuais = [atuais]
        seletor = discord.ui.Select(
            placeholder=placeholder,
            max_values=len(valores) if varios else 1,
            options=[
                discord.SelectOption(
                    label=(rotulos or {}).get(valor, valor),
                    value=valor,
                    default=valor in atuais,
                    emoji="✨" if valor in sugeridas else None,
                    description=(
                        f"Sugestão: {sugeridas[valor]}"[:100] if valor in sugeridas else None
                    ),
                )
                for valor in valores
            ],
            row=row,
        )
        seletor.callback = callback
        self.add_item(seletor)
        return seletor

    def _botao(self, label, callback, row, style=discord.ButtonStyle.secondary, disabled=False):
        botao = discord.ui.Button(label=label, style=style, row=row, disabled=disabled)
        botao.callback = callback
        self.add_item(botao)

    def _botao_textos(self, label, campos, row=3):
        async def abrir(interaction):
            await interaction.response.send_modal(
                TextosModal(self.usuario_id, self.sessao, self.chave, campos)
            )

        self._botao(label, abrir, row)

    async def guardar(self, interaction, textos: dict[str, str] | None = None) -> None:
        """Guarda a escolha e abre a janela de texto se a opção exigir uma.

        ``textos`` liga cada pendência possível desta escolha ao campo que a resolve.
        """
        self.sessao.perfil = normalizar_perfil(self.sessao.perfil)
        self.sessao.salvar_rascunho()
        faltas = pendencias(self.sessao.perfil)
        campos = [campo for falta, campo in (textos or {}).items() if falta in faltas]
        if campos:
            await interaction.response.send_modal(
                TextosModal(self.usuario_id, self.sessao, self.chave, campos)
            )
            return
        await abrir_etapa(interaction, self.usuario_id, self.sessao, self.chave)

    def conferir(self, *chaves: str) -> None:
        """Registra que quem revisa respondeu estas perguntas, mesmo com "nenhum"."""
        self.sessao.perfil["conferidos"] = [
            *self.sessao.perfil.get("conferidos", []), *chaves
        ]

    async def anterior(self, interaction):
        await self._mudar(interaction, -1)

    async def proxima(self, interaction):
        await self._mudar(interaction, 1)

    async def _mudar(self, interaction, passo: int) -> None:
        destino = ETAPAS[indice_etapa(self.chave) + passo]
        await abrir_etapa(interaction, self.usuario_id, self.sessao, destino.chave)

    async def resumo(self, interaction):
        await abrir_painel(interaction, self.usuario_id, self.sessao)


# Rótulo (até 45 letras), exemplo e tamanho máximo de cada texto livre.
TEXTOS_LIVRES = {
    "detalhes_mira": ("Manifestação especial", "Ex.: exige conhecer o nome verdadeiro do alvo.", 500),
    "gatilho": ("Gatilho", "Ex.: quando alguém atravessar a porta marcada.", 300),
    "detalhes_alcance": ("Detalhes do alcance", "Ex.: 12 metros, mesma sala ou sem atravessar paredes.", 300),
    "area": ("Dimensões da área", "Ex.: círculo de 6 m; atinge aliados e adversários.", 500),
    "detalhes_alvo": ("Detalhes do alvo", "Ex.: somente seres vivos ou até três criaturas.", 500),
    "detalhes_quem_reage": ("Quem reage ao feitiço", "Ex.: o dono do objeto enfeitiçado.", 200),
    "detalhes_resposta": ("Como a reação funciona", "Ex.: teste de Percepção contra CD 16 para notar o alvo.", 300),
    "encerramento": ("Como o efeito termina", "Ex.: termina quando o alvo passar em um teste de Fortitude.", 800),
    "detalhes_acumulo": ("O que acontece se for lançado de novo", "Ex.: acumula até três vezes no mesmo alvo.", 300),
}
TEXTOS_OPCIONAIS = {"detalhes_alcance", "detalhes_alvo", "detalhes_resposta"}


class TextosModal(discord.ui.Modal, title="Escreva os detalhes"):
    def __init__(self, usuario_id, sessao, etapa: str, campos):
        super().__init__()
        self.usuario_id, self.sessao, self.etapa = usuario_id, sessao, etapa
        self.campos = {}
        faltas = pendencias(sessao.perfil)
        exigidos = {
            "condição especial do alcance": "detalhes_alcance",
            "condição especial do alvo": "detalhes_alvo",
            "descrição da resposta especial": "detalhes_resposta",
        }
        exigidos = {campo for falta, campo in exigidos.items() if falta in faltas}
        for campo in campos:
            rotulo, exemplo, limite = TEXTOS_LIVRES[campo]
            atual = str(sessao.perfil.get(campo, ""))
            if campo == "detalhes_resposta" and not atual:
                atual = _resumir(sugestao_reacao(sessao.descricao), limite)
            opcional = campo in TEXTOS_OPCIONAIS and campo not in exigidos
            self.campos[campo] = discord.ui.TextInput(
                label=f"{rotulo} (Opcional)" if opcional else rotulo,
                style=discord.TextStyle.paragraph,
                required=not opcional,
                default=atual,
                placeholder=exemplo,
                max_length=max(limite, len(atual)),
            )
            self.add_item(self.campos[campo])

    async def on_submit(self, interaction):
        for campo, texto in self.campos.items():
            self.sessao.perfil[campo] = str(texto).strip()
        if "encerramento" in self.campos:
            self.sessao.perfil["encerramento_tipo"] = "Condição específica"
        self.sessao.perfil = normalizar_perfil(self.sessao.perfil)
        self.sessao.salvar_rascunho()
        await abrir_etapa(interaction, self.usuario_id, self.sessao, self.etapa)


class LancamentoView(EtapaView):
    chave = "lancamento"

    def montar(self):
        perfil = self.sessao.perfil
        self.mira = self._select(
            "Como a magia se manifesta?", MIRAS, perfil.get("mira", ""), 0, self.selecionar_mira,
            menu="mira",
        )
        self.acao = self._select(
            "Que tipo de ação ela gasta?", TIPOS_ACAO, perfil.get("tipo_acao", ""), 1, self.selecionar_acao,
            menu="tipo_acao",
        )
        self.ativacao = self._select(
            "Como ela é ativada?", ATIVACOES, perfil.get("ativacao", ""), 2, self.selecionar_ativacao,
            menu="ativacao",
        )
        campos = []
        if perfil.get("mira") == "Especial":
            campos.append("detalhes_mira")
        if perfil.get("ativacao") == "Preparada":
            campos.append("gatilho")
        if campos:
            self._botao_textos("Escrever detalhes", campos)

    async def selecionar_mira(self, interaction):
        self.sessao.perfil["mira"] = self.mira.values[0]
        await self.guardar(interaction, {"condição especial da manifestação": "detalhes_mira"})

    async def selecionar_acao(self, interaction):
        self.sessao.perfil["tipo_acao"] = self.acao.values[0]
        await self.guardar(interaction)

    async def selecionar_ativacao(self, interaction):
        self.sessao.perfil["ativacao"] = self.ativacao.values[0]
        await self.guardar(interaction, {"gatilho da magia preparada": "gatilho"})


class AlvoView(EtapaView):
    chave = "alvo"

    def montar(self):
        perfil = self.sessao.perfil
        self.alcance = self._select(
            "Até onde o feitiço chega?", ALCANCES, perfil.get("alcance", ""), 0, self.selecionar_alcance
        )
        self.alvo = self._select(
            "O que ele pode atingir?", ALVOS, perfil.get("alvo", ""), 1, self.selecionar_alvo,
            menu="alvo",
        )
        self._botao_textos(
            "Escrever detalhes",
            ["detalhes_alcance", "area" if perfil.get("alvo") == "Área" else "detalhes_alvo"],
        )

    async def selecionar_alcance(self, interaction):
        self.sessao.perfil["alcance"] = self.alcance.values[0]
        await self.guardar(interaction, {"condição especial do alcance": "detalhes_alcance"})

    async def selecionar_alvo(self, interaction):
        self.sessao.perfil["alvo"] = self.alvo.values[0]
        await self.guardar(
            interaction,
            {
                "condição especial do alvo": "detalhes_alvo",
                "dimensões e afetados da área": "area",
            },
        )


class TiposFeiticoView(EtapaView):
    chave = "efeito"

    def montar(self):
        atuais = self.sessao.perfil.get("tipos", [])
        self.seletor = self._select(
            "Escolha um ou mais tipos", TIPOS_EFEITO, atuais, 0, self.selecionar_tipos, varios=True,
            menu="tipos",
        )
        for tipo, modal in (("Dano", DanoModal), ("Cura", CuraModal), ("Proteção", ProtecaoModal)):
            if tipo in atuais:
                self._botao_valores(f"Valores de {tipo}", modal)
        if TIPOS_COM_EFEITO & set(atuais):
            self._botao_valores("Efeito no combate", EfeitoModal)
        sem_resposta = perguntas_sem_resposta(self.sessao.perfil)
        quantidade = len(self.sessao.perfil.get("usos", []))
        self._botao(
            f"Usos diferentes ({quantidade})" if quantidade else "Tem mais de um uso?",
            self.abrir_usos, 2,
        )
        if "usos" in sem_resposta:
            self._botao("Só tem um uso", self.so_um_uso, 2)
        if "efeito" in sem_resposta:
            self._botao("Nenhum efeito no combate", self.nenhum_efeito, 2)

    async def so_um_uso(self, interaction):
        self.conferir("usos")
        await self.guardar(interaction)

    async def nenhum_efeito(self, interaction):
        self.conferir("efeito")
        await self.guardar(interaction)

    async def abrir_usos(self, interaction):
        await abrir_usos(interaction, self.usuario_id, self.sessao)

    def _botao_valores(self, rotulo, modal):
        async def abrir(interaction):
            await interaction.response.send_modal(modal(self.usuario_id, self.sessao))

        self._botao(rotulo, abrir, 1)

    async def selecionar_tipos(self, interaction):
        self.sessao.perfil["tipos"] = list(self.seletor.values)
        await self.guardar(interaction)


def embed_usos(sessao: SessaoFeitico) -> discord.Embed:
    embed = embed_painel(
        f"Usos diferentes — {sessao.arquivo.stem}"[:256],
        "Para feitiços que servem para mais de uma coisa ou mudam de efeito. No combate, "
        "a pessoa escolhe um destes usos antes de lançar.\n\n"
        "Escreva o efeito com as suas palavras: o bot lê dano, cura, barreira, testes e "
        "penalidades na frase.",
    )
    for uso in sessao.perfil.get("usos", [])[:12]:
        cd = uso["cd"]
        rotulo = "CD normal" if not cd else f"CD normal {cd}" if cd[0] in "+-" else f"CD {cd}"
        embed.add_field(
            name=f"{uso['nome']} ({rotulo})"[:256],
            value=f"{_resumir(uso['texto'], 220)}\n🔎 {_resumir(entender_uso(uso), 120)}",
            inline=False,
        )
    restantes = len(sessao.perfil.get("usos", [])) - 12
    if restantes > 0:
        embed.set_footer(text=f"E mais {restantes} uso(s), que aparecem no menu.")
    return embed


async def abrir_usos(interaction, usuario_id: int, sessao: SessaoFeitico) -> None:
    await interaction.response.edit_message(
        content=None, embeds=[embed_usos(sessao)], view=UsosView(usuario_id, sessao)
    )


class UsosView(ViewPrivada):
    """Cadastra os usos de um feitiço que faz mais de uma coisa."""

    def __init__(self, usuario_id: int, sessao: SessaoFeitico):
        super().__init__(usuario_id)
        self.sessao = sessao
        self.usos = sessao.perfil.setdefault("usos", [])
        textos = " ".join(uso["texto"].casefold() for uso in self.usos)
        self.frases = [
            regra for regra in separar_regras(sessao.descricao)[1]
            if regra.casefold().rstrip(".") not in textos
            and not any(uso["texto"].casefold() in regra.casefold() for uso in self.usos)
        ][:25]
        cheio = len(self.usos) >= LIMITE_SELETOR
        if self.frases and not cheio:
            self.nova_frase = self._menu(
                "Criar um uso a partir de uma frase da ficha", self.frases, 0, self.usar_frase
            )
        if self.usos:
            nomes = [uso["nome"] for uso in self.usos]
            self.editar = self._menu("Editar um uso", nomes, 1, self.editar_uso)
            self.remover = self._menu("Remover um uso", nomes, 2, self.remover_uso)
        self._botao("Escrever um uso novo", self.adicionar, discord.ButtonStyle.primary, cheio)
        self._botao("Voltar à etapa", self.voltar)

    def _menu(self, placeholder, rotulos, row, callback):
        menu = discord.ui.Select(
            placeholder=placeholder, row=row,
            options=[
                discord.SelectOption(label=_resumir(rotulo, 100), value=str(indice))
                for indice, rotulo in enumerate(rotulos)
            ],
        )
        menu.callback = callback
        self.add_item(menu)
        return menu

    def _botao(self, label, callback, style=discord.ButtonStyle.secondary, disabled=False):
        botao = discord.ui.Button(label=label, style=style, row=3, disabled=disabled)
        botao.callback = callback
        self.add_item(botao)

    async def usar_frase(self, interaction):
        frase = self.frases[int(self.nova_frase.values[0])]
        await interaction.response.send_modal(UsoModal(self.usuario_id, self.sessao, texto=frase))

    async def adicionar(self, interaction):
        await interaction.response.send_modal(UsoModal(self.usuario_id, self.sessao))

    async def editar_uso(self, interaction):
        await interaction.response.send_modal(
            UsoModal(self.usuario_id, self.sessao, indice=int(self.editar.values[0]))
        )

    async def remover_uso(self, interaction):
        self.usos.pop(int(self.remover.values[0]))
        self.sessao.salvar_rascunho()
        await abrir_usos(interaction, self.usuario_id, self.sessao)

    async def voltar(self, interaction):
        await abrir_etapa(interaction, self.usuario_id, self.sessao, "efeito")


class UsoModal(discord.ui.Modal, title="Uso do feitiço"):
    def __init__(self, usuario_id, sessao, *, indice: int | None = None, texto: str = ""):
        super().__init__()
        self.usuario_id, self.sessao, self.indice = usuario_id, sessao, indice
        uso = (
            sessao.perfil["usos"][indice] if indice is not None
            else {"nome": "", "cd": "", "texto": texto}
        )
        self.nome = discord.ui.TextInput(
            label="Nome do uso", default=uso["nome"], max_length=60,
            placeholder="Ex.: Contra aracnídeos mágicos",
        )
        self.cd = discord.ui.TextInput(
            label="Mudança na CD (Opcional)", default=uso["cd"], required=False, max_length=4,
            placeholder="Vazio: CD normal. +2: soma 2. 14: a CD passa a ser 14.",
        )
        self.texto = discord.ui.TextInput(
            label="O que acontece neste uso", style=discord.TextStyle.paragraph,
            default=uso["texto"], max_length=max(600, len(uso["texto"])),
            placeholder="Ex.: Causa 4d8+6 de dano elétrico quando usado ofensivamente.",
        )
        for campo in (self.nome, self.cd, self.texto):
            self.add_item(campo)

    async def on_submit(self, interaction):
        usos = self.sessao.perfil["usos"]
        nome = " ".join(str(self.nome).replace("—", "-").split())
        cd = str(self.cd).replace(" ", "")
        texto = " ".join(str(self.texto).replace("**", "").split())
        outros = [uso for posicao, uso in enumerate(usos) if posicao != self.indice]
        erro = ""
        if not nome or not texto:
            erro = "O uso precisa de um nome e de uma frase."
        elif not re.fullmatch(r"[+-]?\d{1,2}|", cd):
            erro = "A CD precisa ser um número, como +2 ou 14, ou ficar vazia."
        elif normalizar_rotulo(nome) in {normalizar_rotulo(uso["nome"]) for uso in outros}:
            erro = f"Já existe um uso chamado {nome}."
        if erro:
            await interaction.response.send_message(f"{erro} Nada foi mudado.", ephemeral=True)
            return
        novo = {"nome": nome, "cd": cd, "texto": texto}
        if self.indice is None:
            usos.append(novo)
        else:
            # A mesma frase costuma estar na descrição; as duas mudam juntas.
            self.sessao.descricao = self.sessao.descricao.replace(
                usos[self.indice]["texto"], texto
            )
            usos[self.indice] = novo
        self.sessao.salvar_rascunho()
        await abrir_usos(interaction, self.usuario_id, self.sessao)


class ReacaoView(EtapaView):
    chave = "reacao"

    def montar(self):
        perfil = self.sessao.perfil
        self.quem = self._select(
            "Quem reage ao feitiço?", QUEM_REAGE, perfil.get("quem_reage", ""), 0, self.selecionar_quem,
            menu="quem_reage",
        )
        self.respostas = self._select(
            "Como essa pessoa pode reagir?", RESPOSTAS, perfil.get("respostas", []), 1,
            self.selecionar_respostas, varios=True, menu="respostas",
        )
        campos = ["detalhes_resposta"]
        if perfil.get("quem_reage") == "Outro":
            campos.insert(0, "detalhes_quem_reage")
        self._botao_textos("Escrever como a reação funciona", campos)

    async def selecionar_quem(self, interaction):
        self.sessao.perfil["quem_reage"] = self.quem.values[0]
        if self.quem.values[0] != "Outro":
            self.sessao.perfil["detalhes_quem_reage"] = ""
        if self.quem.values[0] == "Ninguém":
            self.sessao.perfil["respostas"] = ["Nenhuma"]
            self.conferir("respostas")
        await self.guardar(interaction, {"quem reage ao feitiço": "detalhes_quem_reage"})

    async def selecionar_respostas(self, interaction):
        self.sessao.perfil["respostas"] = list(self.respostas.values)
        self.conferir("respostas")
        await self.guardar(interaction, {"descrição da resposta especial": "detalhes_resposta"})


FRASES_ENCERRAMENTO = {
    "Uso único (instantâneo)": "O feitiço é de uso único: seu efeito se resolve imediatamente após a execução e não permanece ativo.",
    "Sustentado": "O efeito permanece ativo enquanto for sustentado. Ele se encerra quando o conjurador o desfaz ou perde a concentração.",
    "Duração definida": "O efeito se encerra quando a duração indicada se esgota.",
    "Preparado": "A magia permanece preparada até que o gatilho seja ativado ou o conjurador a desfaça.",
    "Até o fim da cena": "O efeito permanece ativo até o fim da cena, salvo se for desfeito antes por outra condição.",
    "Proteção com PV": "O efeito se encerra quando sua duração termina, quando o conjurador o desfaz ou quando a proteção perde todos os seus PV.",
}


class DuracaoView(EtapaView):
    chave = "duracao"

    def montar(self):
        perfil = self.sessao.perfil
        unidade = perfil.get("duracao", {}).get("unidade", "")
        self.unidade = self._select(
            "Quanto tempo dura?", UNIDADES_DURACAO, unidade, 0, self.selecionar_unidade,
            rotulos={"Minuto": "Minuto(s)", "Hora": "Hora(s)", "Dia": "Dia(s)"},
            menu="unidade",
        )
        tipo = perfil.get("encerramento_tipo", "")
        self.encerramento = self._select(
            "Como o efeito termina?", (*FRASES_ENCERRAMENTO, "Condição específica"),
            "Condição específica" if encerramento_proprio(perfil) else tipo,
            1, self.selecionar_encerramento, menu="encerramento",
        )
        self.acumulo = self._select(
            "E se for lançado de novo no mesmo alvo?", ACUMULOS, perfil.get("acumulo", ""), 2,
            self.selecionar_acumulo,
        )
        if unidade and unidade != "Instantâneo":
            self._botao("Escrever a duração", self.editar_duracao, 3)
        campos = []
        if tipo == "Condição específica" or encerramento_proprio(perfil):
            campos.append("encerramento")
        if perfil.get("acumulo") == "Especial":
            campos.append("detalhes_acumulo")
        if campos:
            self._botao_textos("Escrever detalhes", campos)

    async def editar_duracao(self, interaction):
        await interaction.response.send_modal(DuracaoModal(self.usuario_id, self.sessao))

    async def selecionar_unidade(self, interaction):
        duracao = self.sessao.perfil.setdefault("duracao", {})
        unidade = self.unidade.values[0]
        duracao["unidade"] = unidade
        if unidade == "Instantâneo":
            duracao.update(valor="", especial="", fora_combate="", em_combate="")
        elif unidade == "Especial":
            duracao["valor"] = ""
        else:
            duracao.update(especial="", fora_combate="", em_combate="")
        if {
            "quantidade da duração",
            "duração especial ou duração dentro e fora de combate",
        } & set(pendencias(self.sessao.perfil)):
            self.sessao.perfil = normalizar_perfil(self.sessao.perfil)
            self.sessao.salvar_rascunho()
            await self.editar_duracao(interaction)
            return
        await self.guardar(interaction)

    async def selecionar_encerramento(self, interaction):
        tipo = self.encerramento.values[0]
        perfil = self.sessao.perfil
        if tipo in FRASES_ENCERRAMENTO:
            perfil["encerramento"] = FRASES_ENCERRAMENTO[tipo]
        elif not encerramento_proprio(perfil):
            # A frase pronta da opção anterior não serve como texto próprio.
            perfil["encerramento"] = ""
        perfil["encerramento_tipo"] = tipo
        textos = {"interrupção ou encerramento": "encerramento"}
        await self.guardar(interaction, None if tipo in FRASES_ENCERRAMENTO else textos)

    async def selecionar_acumulo(self, interaction):
        self.sessao.perfil["acumulo"] = self.acumulo.values[0]
        await self.guardar(interaction, {"descrição do acúmulo especial": "detalhes_acumulo"})


class DefesaContraView(EtapaView):
    chave = "defesa"

    def montar(self):
        perfil = self.sessao.perfil
        momento = perfil.get("defesa", {}).get("momento", "Não é defesa")
        self.momento = self._select(
            "Pode ser usado como defesa?", MOMENTOS_DEFESA, momento, 0, self.selecionar_momento,
            menu="momento",
        )
        sem_resposta = perguntas_sem_resposta(perfil)
        if "momento" in sem_resposta:
            for opcao in self.momento.options:
                opcao.default = False
        self.sugeridas = (defesas_sugeridas(self.sessao) if perfil.get("tipos") else None) or []
        # Uma linha por pergunta: escolher, dizer que não há nada, remover.
        for linha, (chave, escolher, abrir, nenhum, marcar, remover, limpar) in enumerate((
            (
                "alvos", "Escolher feitiços que este anula", self.escolher_anulados,
                "Não anula nenhum", self.marcar_nao_anula,
                "Remover dos que este anula", self.limpar_anulados,
            ),
            (
                "propria", "Escolher feitiços que anulam este", self.escolher_contra_de,
                "Nenhum anula este", self.marcar_nada_anula,
                "Remover dos que anulam este", self.limpar_contra_de,
            ),
            (
                "defesas", "Escolher defesas que bloqueiam este", self.escolher_defesas,
                "Nenhuma defesa bloqueia", self.marcar_nenhuma_defesa,
                "Remover das defesas", self.limpar_defesas,
            ),
        ), start=1):
            falta = chave in sem_resposta
            self._botao(
                escolher, abrir, linha,
                discord.ButtonStyle.primary if falta else discord.ButtonStyle.secondary,
            )
            if chave == "defesas" and self.sugeridas:
                self._botao(
                    f"✨ Defesas sugeridas ({len(self.sugeridas)})", self.ver_sugeridas, linha,
                    discord.ButtonStyle.primary if falta else discord.ButtonStyle.secondary,
                )
            if _nomes_contramagia(perfil, chave):
                self._botao(remover, limpar, linha)
            elif falta:
                self._botao(nenhum, marcar, linha)
            else:
                self._botao(f"✅ {nenhum}", marcar, linha, discord.ButtonStyle.success)
        if momento != "Não é defesa":
            self._botao("Detalhes da defesa", self.detalhes_defesa, 4)

    async def ver_sugeridas(self, interaction):
        await abrir_defesas_sugeridas(interaction, self.usuario_id, self.sessao, self.sugeridas)

    async def _alternar_nenhum(self, interaction, chave: str):
        """Marca que não há nada nesta pergunta; clicar de novo desmarca."""
        conferidos = self.sessao.perfil.get("conferidos", [])
        if chave in conferidos:
            self.sessao.perfil["conferidos"] = [item for item in conferidos if item != chave]
        else:
            self.conferir(chave)
        await self.guardar(interaction)

    async def marcar_nao_anula(self, interaction):
        await self._alternar_nenhum(interaction, "alvos")

    async def marcar_nada_anula(self, interaction):
        await self._alternar_nenhum(interaction, "propria")

    async def marcar_nenhuma_defesa(self, interaction):
        await self._alternar_nenhum(interaction, "defesas")

    async def selecionar_momento(self, interaction):
        self.sessao.perfil.setdefault("defesa", {})["momento"] = self.momento.values[0]
        self.conferir("momento")
        if "ocasiões da defesa" in pendencias(self.sessao.perfil):
            self.sessao.salvar_rascunho()
            await self.detalhes_defesa(interaction)
            return
        await self.guardar(interaction)

    async def detalhes_defesa(self, interaction):
        await interaction.response.send_modal(DetalhesDefesaModal(self.usuario_id, self.sessao))

    async def escolher_anulados(self, interaction):
        await self._escolher(
            interaction, "alvos", "Feitiços que este anula",
            f"Selecione os feitiços que **{self.sessao.arquivo.stem}** anula.",
        )

    async def escolher_contra_de(self, interaction):
        await self._escolher(
            interaction, "propria", "Feitiços que anulam este",
            f"Escolha quais feitiços anulam **{self.sessao.arquivo.stem}**.",
        )

    async def escolher_defesas(self, interaction):
        await self._escolher(
            interaction, "defesas", "Defesas que bloqueiam este",
            f"Escolha quais defesas bloqueiam **{self.sessao.arquivo.stem}**.",
        )

    async def _escolher(self, interaction, destino, titulo, texto):
        await interaction.response.edit_message(
            embed=embed_painel(
                titulo, f"{_estado_selecao_contramagia(self.sessao, None, destino)}\n{texto}"
            ),
            view=SeletorContramagiaCategoriaView(self.usuario_id, self.sessao, destino),
        )

    async def limpar_anulados(self, interaction):
        await abrir_limpeza_contramagia(interaction, self.usuario_id, self.sessao, "alvos")

    async def limpar_contra_de(self, interaction):
        await abrir_limpeza_contramagia(interaction, self.usuario_id, self.sessao, "propria")

    async def limpar_defesas(self, interaction):
        await abrir_limpeza_contramagia(interaction, self.usuario_id, self.sessao, "defesas")


def embed_defesas_sugeridas(sessao: SessaoFeitico, sugeridas: list[Sugestao]) -> discord.Embed:
    embed = embed_painel(
        f"✨ Defesas sugeridas — {sessao.arquivo.stem}"[:256],
        f"{_estado_selecao_contramagia(sessao, None, 'defesas')}\n"
        "Li o que a ficha de cada defesa diz. Marque no menu as que você aceita.",
    )
    for titulo, certa in (("A ficha confirma", True), ("Talvez, você decide", False)):
        linhas = [f"**{item.nome}**: {item.motivo}." for item in sugeridas if item.certa is certa]
        # Um campo do Discord aceita 1024 caracteres.
        for inicio in range(0, len(linhas), 8):
            embed.add_field(
                name=titulo if not inicio else "\u200b",
                value=_resumir("\n".join(linhas[inicio:inicio + 8]), 1024),
                inline=False,
            )
    return embed


async def abrir_defesas_sugeridas(
    interaction, usuario_id: int, sessao: SessaoFeitico, sugeridas: list[Sugestao]
) -> None:
    await interaction.response.edit_message(
        content=None,
        embeds=[embed_defesas_sugeridas(sessao, sugeridas)],
        view=DefesasSugeridasView(usuario_id, sessao, sugeridas),
    )


class DefesasSugeridasView(ViewPrivada):
    """Mostra as defesas sugeridas e guarda na hora as que a pessoa aceitar."""

    def __init__(self, usuario_id: int, sessao: SessaoFeitico, sugeridas: list[Sugestao]):
        super().__init__(usuario_id)
        self.sessao, self.sugeridas = sessao, sugeridas[:LIMITE_SELETOR]
        atuais = _nomes_contramagia(sessao.perfil, "defesas")
        self.menu = discord.ui.Select(
            placeholder="Marque as defesas que bloqueiam este feitiço",
            min_values=0,
            max_values=len(self.sugeridas),
            options=[
                discord.SelectOption(
                    label=item.nome[:100], value=item.nome, default=item.nome in atuais,
                    emoji="✨" if item.certa else None, description=item.motivo[:100],
                )
                for item in self.sugeridas
            ],
            row=0,
        )
        self.menu.callback = self.selecionar
        self.add_item(self.menu)
        certas = [item.nome for item in self.sugeridas if item.certa]
        if set(certas) - set(atuais):
            self._botao(
                f"Aceitar as confirmadas ({len(certas)})", self.aceitar_certas,
                discord.ButtonStyle.success,
            )
        self._botao("Voltar à etapa", self.voltar)

    def _botao(self, label, callback, style=discord.ButtonStyle.secondary):
        botao = discord.ui.Button(label=label, style=style, row=1)
        botao.callback = callback
        self.add_item(botao)

    async def _guardar(self, interaction, nomes: list[str]) -> None:
        _guardar_nomes_vinculo(self.sessao.perfil, "defesas", nomes)
        self.sessao.perfil = normalizar_perfil(self.sessao.perfil)
        self.sessao.salvar_rascunho()
        await abrir_defesas_sugeridas(interaction, self.usuario_id, self.sessao, self.sugeridas)

    async def selecionar(self, interaction):
        # As defesas escolhidas à mão, fora desta lista, continuam.
        desta_lista = {item.nome for item in self.sugeridas}
        outras = [
            nome for nome in _nomes_contramagia(self.sessao.perfil, "defesas")
            if nome not in desta_lista
        ]
        await self._guardar(interaction, outras + list(self.menu.values))

    async def aceitar_certas(self, interaction):
        await self._guardar(
            interaction,
            _nomes_contramagia(self.sessao.perfil, "defesas")
            + [item.nome for item in self.sugeridas if item.certa],
        )

    async def voltar(self, interaction):
        await abrir_etapa(interaction, self.usuario_id, self.sessao, "defesa")


VIEWS_ETAPAS = {
    view.chave: view
    for view in (
        LancamentoView, AlvoView, TiposFeiticoView, ReacaoView, DuracaoView, DefesaContraView,
    )
}


class DuracaoModal(discord.ui.Modal, title="Detalhes da duração"):
    def __init__(self, usuario_id, sessao):
        super().__init__()
        self.usuario_id, self.sessao = usuario_id, sessao
        duracao = sessao.perfil.get("duracao", {})
        self.especial = duracao.get("unidade") == "Especial"
        if self.especial:
            self.descricao = discord.ui.TextInput(
                label="Duração especial (Opcional)", required=False,
                placeholder="Ex.: varia conforme a situação.",
                default=duracao.get("especial", ""), max_length=300,
            )
            self.fora = discord.ui.TextInput(
                label="Fora de combate (Opcional)", required=False,
                placeholder="Ex.: 8 hora(s)", default=duracao.get("fora_combate", ""), max_length=100,
            )
            self.combate = discord.ui.TextInput(
                label="Em combate (Opcional)", required=False,
                placeholder="Ex.: 3 rodadas", default=duracao.get("em_combate", ""), max_length=100,
            )
            for item in (self.descricao, self.fora, self.combate):
                self.add_item(item)
        else:
            unidade_salva = duracao.get("unidade", "")
            unidade = {
                "Minuto": "minuto(s)",
                "Hora": "hora(s)",
                "Dia": "dia(s)",
                "Cena": "cena(s)",
            }.get(unidade_salva, str(unidade_salva or "duração").casefold())
            obrigatoria = unidade_salva != "Cena"
            self.valor = discord.ui.TextInput(
                label="Quantidade (Obrigatório)" if obrigatoria else "Quantidade (Opcional)",
                required=obrigatoria,
                placeholder=f"Ex.: 2 {unidade} ou 1d4+2 {unidade}.",
                default=duracao.get("valor", ""), max_length=50,
            )
            self.add_item(self.valor)

    async def on_submit(self, interaction):
        duracao = self.sessao.perfil.setdefault("duracao", {})
        if self.especial:
            duracao["especial"] = str(self.descricao).strip()
            duracao["fora_combate"] = str(self.fora).strip()
            duracao["em_combate"] = str(self.combate).strip()
        else:
            duracao["valor"] = str(self.valor).strip()
        self.sessao.perfil = normalizar_perfil(self.sessao.perfil)
        self.sessao.salvar_rascunho()
        await abrir_etapa(interaction, self.usuario_id, self.sessao, "duracao")


class DanoModal(discord.ui.Modal, title="Dano"):
    def __init__(self, usuario_id, sessao):
        super().__init__(); self.usuario_id, self.sessao = usuario_id, sessao; dano=sessao.perfil.get("dano",{})
        self.inicial=discord.ui.TextInput(label="Dano inicial (Opcional)",required=False,default=dano.get("inicial",""),placeholder="Ex.: 2d6+2")
        self.tipo_inicial=discord.ui.TextInput(label="Tipo do dano inicial (Opcional)",required=False,default=dano.get("tipo_inicial",""),placeholder="Ex.: ígneo")
        self.sustentado=discord.ui.TextInput(label="Dano sustentado (Opcional)",required=False,default=dano.get("sustentado",""),placeholder="Ex.: +2")
        self.tipo_sustentado=discord.ui.TextInput(label="Tipo do dano sustentado (Opcional)",required=False,default=dano.get("tipo_sustentado",""),placeholder="Ex.: elétrico")
        self.frequencia=discord.ui.TextInput(label="Frequência sustentada (Opcional)",required=False,default=dano.get("frequencia",""),placeholder="Ex.: por turno")
        for item in (self.inicial,self.tipo_inicial,self.sustentado,self.tipo_sustentado,self.frequencia):self.add_item(item)
    async def on_submit(self,interaction):
        self.sessao.perfil["dano"]={"inicial":str(self.inicial).strip(),"tipo_inicial":str(self.tipo_inicial).strip(),"sustentado":str(self.sustentado).strip(),"tipo_sustentado":str(self.tipo_sustentado).strip(),"frequencia":str(self.frequencia).strip()}
        self.sessao.salvar_rascunho();await abrir_etapa(interaction, self.usuario_id, self.sessao, "efeito")


class CuraModal(discord.ui.Modal, title="Cura"):
    def __init__(self,usuario_id,sessao):
        super().__init__();self.usuario_id,self.sessao=usuario_id,sessao;cura=sessao.perfil.get("cura",{})
        self.formula=discord.ui.TextInput(label="Fórmula de cura (Obrigatório)",default=cura.get("formula",""),placeholder="Ex.: 3d6 + Bônus de Medicina de Cura")
        self.recurso=discord.ui.TextInput(label="Recurso recuperado (Obrigatório)",default=cura.get("recurso","vida"),placeholder="Ex.: vida, alma ou PH")
        self.frequencia=discord.ui.TextInput(label="Frequência (Opcional)",required=False,default=cura.get("frequencia",""),placeholder="Ex.: por turno sustentado")
        self.continua=discord.ui.TextInput(label="Cura extra por rodada (Opcional)",required=False,default=cura.get("continua",""),placeholder="Ex.: 6 ou 1d4+1",max_length=50)
        self.rodadas=discord.ui.TextInput(label="Por quantas rodadas? (Opcional)",required=False,default=cura.get("rodadas",""),placeholder="Ex.: 2",max_length=20)
        for item in (self.formula,self.recurso,self.frequencia,self.continua,self.rodadas):self.add_item(item)
    async def on_submit(self,interaction):
        self.sessao.perfil["cura"]={"formula":str(self.formula).strip(),"recurso":str(self.recurso).strip(),"frequencia":str(self.frequencia).strip(),"continua":str(self.continua).strip(),"rodadas":str(self.rodadas).strip()}
        self.sessao.salvar_rascunho();await abrir_etapa(interaction, self.usuario_id, self.sessao, "efeito")


class EfeitoModal(discord.ui.Modal, title="Efeito no combate"):
    def __init__(self, usuario_id, sessao):
        super().__init__()
        self.usuario_id, self.sessao = usuario_id, sessao
        efeito = sessao.perfil.get("efeito_combate", {})
        self.condicao = discord.ui.TextInput(
            label="Condição (Opcional)", required=False, default=efeito.get("condicao", ""),
            placeholder="Ex.: Paralisado, Cego ou Protegido.", max_length=80,
        )
        self.regra = discord.ui.TextInput(
            label="O que muda no combate (Opcional)", required=False,
            style=discord.TextStyle.paragraph, default=efeito.get("regra", ""),
            placeholder="Ex.: Durante 1d4 turnos, o alvo recebe debuff de 1d4 em testes de pontaria.", max_length=300,
        )
        self.add_item(self.condicao)
        self.add_item(self.regra)

    async def on_submit(self, interaction):
        self.sessao.perfil["efeito_combate"] = {
            "condicao": str(self.condicao).strip(), "regra": str(self.regra).strip(),
        }
        self.sessao.salvar_rascunho()
        await abrir_etapa(interaction, self.usuario_id, self.sessao, "efeito")


class ProtecaoModal(discord.ui.Modal, title="Proteção"):
    def __init__(self,usuario_id,sessao):
        super().__init__();self.usuario_id,self.sessao=usuario_id,sessao;protecao=sessao.perfil.get("protecao",{})
        self.pv=discord.ui.TextInput(label="PV da proteção (Opcional)",required=False,default=protecao.get("pv",""),placeholder="Ex.: 4")
        self.cobertura=discord.ui.TextInput(label="Cobertura da proteção (Obrigatório)",style=discord.TextStyle.paragraph,default=protecao.get("cobertura",""),placeholder="Ex.: protege contra fogo e impactos físicos.",max_length=800)
        self.reducao=discord.ui.TextInput(label="Absorção ou redução (Opcional)",required=False,default=protecao.get("reducao",""),placeholder="Ex.: reduz 2 de dano ígneo.",max_length=300)
        for item in (self.pv,self.cobertura,self.reducao):self.add_item(item)
    async def on_submit(self,interaction):
        self.sessao.perfil["protecao"]={"pv":str(self.pv).strip(),"cobertura":str(self.cobertura).strip(),"reducao":str(self.reducao).strip()}
        self.sessao.salvar_rascunho();await abrir_etapa(interaction, self.usuario_id, self.sessao, "efeito")


def _grupos_contramagia(categoria: str) -> list[tuple[str, str, list[Path]]]:
    return grupos_revisao(arquivos_categoria(categoria))


def _rotulo_vinculo(sessao: SessaoFeitico, destino: str) -> str:
    if destino == "defesas":
        return f"Defesas contra {sessao.arquivo.stem}"
    if destino == "alvos":
        return f"Feitiços anulados por {sessao.arquivo.stem}"
    return f"Contra-feitiço de {sessao.arquivo.stem}"


def _titulo_escolha(destino: str) -> str:
    return "Escolher defesa" if destino == "defesas" else "Escolher contra-feitiço"


def _titulo_limpeza(destino: str) -> str:
    return (
        "Remover defesas" if destino == "defesas" else "Limpar relação de contra-feitiço"
    )


def _guardar_nomes_vinculo(perfil: dict[str, Any], destino: str, nomes: list[str]) -> None:
    if destino == "defesas":
        perfil["bloqueio"] = list(nomes)
    elif destino == "propria":
        perfil["contramagia"] = list(nomes)
    else:
        perfil.setdefault("contra_feitico", {})["feiticos"] = list(nomes)


@dataclass
class EstadoSelecaoContramagia:
    destino: str
    nomes: list[str]
    originais: list[str]
    referencias: dict[str, list[str]] | None = None
    # A pessoa escolheu "Nenhum", e não só deixou a lista vazia.
    nenhum: bool = False


def _nomes_contramagia(perfil: dict[str, Any], destino: str) -> list[str]:
    if destino == "propria":
        nomes = perfil.get("contramagia", [])
    elif destino == "defesas":
        nomes = perfil.get("bloqueio", [])
    else:
        contra = perfil.get("contra_feitico") or {}
        nomes = contra.get("feiticos", []) if isinstance(contra, dict) else []
    if isinstance(nomes, str):
        nomes = [nomes] if nomes.strip() else []
    return list(dict.fromkeys(str(nome).strip() for nome in nomes if str(nome).strip()))


def _estado_selecao_contramagia(
    sessao: SessaoFeitico,
    estado: EstadoSelecaoContramagia | None,
    destino: str,
) -> str:
    if estado is not None:
        nomes = estado.nomes
        pendente = nomes != estado.originais
    else:
        nomes = _nomes_contramagia(sessao.perfil, destino)
        pendente = False
    contra_atual = ", ".join(nomes) or "--"
    if pendente:
        contra_atual += " (pendente)"
    return f"**{_rotulo_vinculo(sessao, destino)}:** {contra_atual}"


def _referencias_contramagia() -> dict[str, list[str]]:
    referencias: dict[str, set[str]] = {}

    def registrar(nome_ficha: str, perfil: dict[str, Any]) -> None:
        for nome_contra in _nomes_contramagia(perfil, "propria"):
            if nome_contra.casefold() != nome_ficha.casefold():
                referencias.setdefault(nome_contra.casefold(), set()).add(nome_ficha)

    for arquivo in PASTA_FEITICOS.rglob("*.md"):
        try:
            perfil = extrair_perfil(arquivo.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if perfil:
            registrar(arquivo.stem, perfil)

    for chave, rascunho in _ler_json(ARQUIVO_RASCUNHOS).items():
        if not isinstance(rascunho, dict) or not isinstance(rascunho.get("perfil"), dict):
            continue
        registrar(Path(chave).stem, normalizar_perfil(rascunho["perfil"]))
    return {chave: sorted(nomes, key=str.casefold) for chave, nomes in referencias.items()}


def _confirmar_selecao_contramagia(sessao: SessaoFeitico, estado: EstadoSelecaoContramagia) -> None:
    _guardar_nomes_vinculo(sessao.perfil, estado.destino, estado.nomes)
    if estado.nenhum and not estado.nomes:
        sessao.perfil["conferidos"] = [*sessao.perfil.get("conferidos", []), estado.destino]
    sessao.perfil = normalizar_perfil(sessao.perfil)
    sessao.salvar_rascunho()


async def _retornar_da_selecao_contramagia(interaction, sessao: SessaoFeitico, destino: str) -> None:
    await abrir_etapa(interaction, interaction.user.id, sessao, "defesa")


class SeletorContramagiaCategoriaView(ViewPrivada):
    def __init__(self, usuario_id: int, sessao: SessaoFeitico, destino: str = "propria", estado: EstadoSelecaoContramagia | None = None):
        super().__init__(usuario_id)
        self.sessao, self.destino = sessao, destino
        self.estado = estado or EstadoSelecaoContramagia(
            destino, _nomes_contramagia(sessao.perfil, destino), _nomes_contramagia(sessao.perfil, destino)
        )
        categorias = sorted((p.name for p in PASTA_FEITICOS.iterdir() if p.is_dir()), key=str.casefold)
        opcoes = [
            discord.SelectOption(label=nome[:100], value=nome)
            for nome in categorias[:24]
        ]
        opcoes.insert(0, discord.SelectOption(label="Nenhum", value="__nenhum__"))
        seletor = discord.ui.Select(
            placeholder=(
                "Escolha a categoria da defesa"
                if destino == "defesas"
                else "Escolha a categoria do contra-feitiço"
            ),
            options=opcoes,
            row=0,
        )
        seletor.callback = self.selecionar
        self.add_item(seletor)
        confirmar = discord.ui.Button(label="Confirmar", style=discord.ButtonStyle.success, row=3)
        confirmar.callback = self.confirmar
        self.add_item(confirmar)
        voltar = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.secondary, row=4)
        voltar.callback = self.voltar
        self.add_item(voltar)

    async def selecionar(self, interaction):
        categoria = interaction.data["values"][0]
        if categoria == "__nenhum__":
            self.estado.nomes = []
            self.estado.nenhum = True
            await interaction.response.edit_message(
                embed=embed_painel(
                    _titulo_escolha(self.destino),
                    f"{_estado_selecao_contramagia(self.sessao, self.estado, self.destino)}\nNenhum vínculo selecionado. Confirme para salvar.",
                ),
                view=self,
            )
            return
        grupos = _grupos_contramagia(categoria)
        view = SeletorContramagiaGrupoView(self.usuario_id, self.sessao, categoria, self.destino, self.estado)
        texto = f"{_estado_selecao_contramagia(self.sessao, self.estado, self.destino)}\nCategoria: **{categoria}**\nEscolha o ano de desbloqueio ou a subcategoria."
        if not grupos:
            texto = f"Não há feitiços disponíveis na categoria **{categoria}**."
        await interaction.response.edit_message(embed=embed_painel(_titulo_escolha(self.destino), texto), view=view)

    async def voltar(self, interaction):
        await _retornar_da_selecao_contramagia(interaction, self.sessao, self.destino)

    async def confirmar(self, interaction):
        _confirmar_selecao_contramagia(self.sessao, self.estado)
        await _retornar_da_selecao_contramagia(interaction, self.sessao, self.destino)


class SeletorContramagiaGrupoView(ViewPrivada):
    def __init__(self, usuario_id: int, sessao: SessaoFeitico, categoria: str, destino: str = "propria", estado: EstadoSelecaoContramagia | None = None):
        super().__init__(usuario_id)
        self.sessao, self.categoria, self.destino = sessao, categoria, destino
        self.estado = estado or EstadoSelecaoContramagia(
            destino, _nomes_contramagia(sessao.perfil, destino), _nomes_contramagia(sessao.perfil, destino)
        )
        self.grupos = _grupos_contramagia(categoria)
        if self.grupos:
            seletor = discord.ui.Select(
                placeholder="Ano de desbloqueio ou subcategoria",
                options=[discord.SelectOption(label=(rotulo if tipo == "Ano" else f"{tipo}: {rotulo}")[:100], value=str(i)) for i, (tipo, rotulo, _) in enumerate(self.grupos[:25])],
                row=0,
            )
            seletor.callback = self.selecionar
            self.add_item(seletor)
        voltar = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.secondary, row=4)
        voltar.callback = self.voltar
        self.add_item(voltar)
        confirmar = discord.ui.Button(label="Confirmar", style=discord.ButtonStyle.success, row=3)
        confirmar.callback = self.confirmar
        self.add_item(confirmar)

    async def selecionar(self, interaction):
        grupo = self.grupos[int(interaction.data["values"][0])]
        view = SeletorContramagiaFeiticoView(self.usuario_id, self.sessao, self.categoria, grupo, self.destino, estado=self.estado)
        await interaction.response.edit_message(embed=embed_painel(_titulo_escolha(self.destino), f"{_estado_selecao_contramagia(self.sessao, self.estado, self.destino)}\nCategoria: **{self.categoria}**\n{grupo[0]}: **{grupo[1]}**\nSelecione um ou mais feitiços."), view=view)

    async def voltar(self, interaction):
        await interaction.response.edit_message(embed=embed_painel(_titulo_escolha(self.destino), "Escolha primeiro a categoria."), view=SeletorContramagiaCategoriaView(self.usuario_id, self.sessao, self.destino, self.estado))

    async def confirmar(self, interaction):
        _confirmar_selecao_contramagia(self.sessao, self.estado)
        await _retornar_da_selecao_contramagia(interaction, self.sessao, self.destino)


class SeletorContramagiaFeiticoView(ViewPrivada):
    def __init__(self, usuario_id: int, sessao: SessaoFeitico, categoria: str, grupo, destino: str = "propria", pagina: int = 0, estado: EstadoSelecaoContramagia | None = None):
        super().__init__(usuario_id)
        self.sessao, self.categoria, self.grupo, self.destino = sessao, categoria, grupo, destino
        self.estado = estado or EstadoSelecaoContramagia(
            destino, _nomes_contramagia(sessao.perfil, destino), _nomes_contramagia(sessao.perfil, destino)
        )
        self.paginas = [grupo[2][i:i + LIMITE_SELETOR] for i in range(0, len(grupo[2]), LIMITE_SELETOR)] or [[]]
        self.pagina = max(0, min(pagina, len(self.paginas) - 1))
        arquivos = self.paginas[self.pagina]
        if self.estado.referencias is None:
            # Uma defesa bloqueia vários feitiços: não há vínculo anterior a avisar.
            self.estado.referencias = (
                {} if destino == "defesas" else _referencias_contramagia()
            )
        referencias = self.estado.referencias
        if arquivos:
            seletor = discord.ui.Select(
                placeholder="Selecione um ou mais feitiços",
                min_values=0,
                max_values=len(arquivos),
                options=[
                    discord.SelectOption(
                        label=arquivo.stem[:100],
                        value=arquivo.stem,
                        description=(
                            None
                            if destino == "defesas"
                            else (
                                "Já é contra-feitiço de: "
                                + ", ".join(referencias.get(arquivo.stem.casefold(), []))
                            )[:100]
                        ),
                        default=arquivo.stem in self.estado.nomes,
                    )
                    for arquivo in arquivos
                ],
                row=0,
            )
            seletor.callback = self.selecionar
            self.add_item(seletor)
        if len(self.paginas) > 1:
            anterior = discord.ui.Button(label="Anterior", style=discord.ButtonStyle.secondary, disabled=self.pagina == 0, row=2)
            anterior.callback = self.pagina_anterior
            self.add_item(anterior)
            proxima = discord.ui.Button(label="Próxima", style=discord.ButtonStyle.secondary, disabled=self.pagina == len(self.paginas) - 1, row=2)
            proxima.callback = self.proxima_pagina
            self.add_item(proxima)
        voltar = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.secondary, row=4)
        voltar.callback = self.voltar
        self.add_item(voltar)
        confirmar = discord.ui.Button(label="Confirmar", style=discord.ButtonStyle.success, row=3)
        confirmar.callback = self.confirmar
        self.add_item(confirmar)

    async def selecionar(self, interaction):
        valores = set(interaction.data.get("values", []))
        escopo = {arquivo.stem for arquivo in self.paginas[self.pagina]}
        self.estado.nomes = [
            nome for nome in self.estado.nomes if nome not in escopo
        ] + [arquivo.stem for arquivo in self.paginas[self.pagina] if arquivo.stem in valores]
        view = SeletorContramagiaFeiticoView(
            self.usuario_id, self.sessao, self.categoria, self.grupo, self.destino,
            self.pagina, self.estado,
        )
        referencias = self.estado.referencias or {}
        avisos = [
            f"{nome}: já é contra-feitiço de {', '.join(referencias[nome.casefold()])}."
            for nome in self.estado.nomes
            if nome.casefold() in referencias
        ]
        texto = _estado_selecao_contramagia(self.sessao, self.estado, self.destino)
        if avisos:
            texto += "\n\n**Vínculos existentes:**\n" + "\n".join(avisos)
        await interaction.response.edit_message(embed=embed_painel(_titulo_escolha(self.destino), texto), view=view)

    async def pagina_anterior(self, interaction):
        await self._trocar_pagina(interaction, self.pagina - 1)

    async def proxima_pagina(self, interaction):
        await self._trocar_pagina(interaction, self.pagina + 1)

    async def _trocar_pagina(self, interaction, pagina):
        view = SeletorContramagiaFeiticoView(self.usuario_id, self.sessao, self.categoria, self.grupo, self.destino, pagina, self.estado)
        await interaction.response.edit_message(
            embed=embed_painel(
                _titulo_escolha(self.destino),
                _estado_selecao_contramagia(self.sessao, self.estado, self.destino),
            ),
            view=view,
        )

    async def voltar(self, interaction):
        await interaction.response.edit_message(embed=embed_painel(_titulo_escolha(self.destino), f"{_estado_selecao_contramagia(self.sessao, self.estado, self.destino)}\nCategoria: **{self.categoria}**\nEscolha o ano de desbloqueio ou a subcategoria."), view=SeletorContramagiaGrupoView(self.usuario_id, self.sessao, self.categoria, self.destino, self.estado))

    async def confirmar(self, interaction):
        _confirmar_selecao_contramagia(self.sessao, self.estado)
        await _retornar_da_selecao_contramagia(interaction, self.sessao, self.destino)


async def abrir_limpeza_contramagia(interaction, usuario_id, sessao, destino):
    await interaction.response.edit_message(
        embed=embed_painel(
            _titulo_limpeza(destino),
            f"{_estado_selecao_contramagia(sessao, None, destino)}\nSelecione quais feitiços deseja remover.",
        ),
        view=LimparContramagiasView(usuario_id, sessao, destino=destino),
    )


class LimparContramagiasView(ViewPrivada):
    def __init__(
        self,
        usuario_id: int,
        sessao: SessaoFeitico,
        selecionados: list[str] | None = None,
        pagina: int = 0,
        destino: str = "propria",
    ):
        super().__init__(usuario_id)
        self.sessao = sessao
        self.destino = destino
        self.selecionados = list(selecionados or [])
        existentes = _nomes_contramagia(sessao.perfil, destino)
        self.paginas = [existentes[i:i + LIMITE_SELETOR] for i in range(0, len(existentes), LIMITE_SELETOR)] or [[]]
        self.pagina = max(0, min(pagina, len(self.paginas) - 1))
        opcoes = self.paginas[self.pagina]
        seletor = discord.ui.Select(
            placeholder="Selecione os vínculos para remover",
            min_values=0,
            max_values=len(opcoes),
            options=[
                discord.SelectOption(label=nome[:100], value=nome, default=nome in self.selecionados)
                for nome in opcoes
            ],
            row=0,
        )
        seletor.callback = self.selecionar
        self.add_item(seletor)
        if len(self.paginas) > 1:
            anterior = discord.ui.Button(label="Anterior", style=discord.ButtonStyle.secondary, disabled=self.pagina == 0, row=2)
            anterior.callback = self.pagina_anterior
            self.add_item(anterior)
            proxima = discord.ui.Button(label="Próxima", style=discord.ButtonStyle.secondary, disabled=self.pagina == len(self.paginas) - 1, row=2)
            proxima.callback = self.proxima_pagina
            self.add_item(proxima)
        confirmar = discord.ui.Button(label="Confirmar limpeza", style=discord.ButtonStyle.danger, disabled=not self.selecionados, row=3)
        confirmar.callback = self.confirmar
        self.add_item(confirmar)
        voltar = discord.ui.Button(label="Voltar", style=discord.ButtonStyle.secondary, row=4)
        voltar.callback = self.voltar
        self.add_item(voltar)

    def resumo_status(self) -> str:
        atuais = _nomes_contramagia(self.sessao.perfil, self.destino)
        restantes = [nome for nome in atuais if nome not in set(self.selecionados)]
        texto_contra = ", ".join(restantes) or "Nenhum"
        if self.selecionados:
            texto_contra += " (pendente)"
        return f"**{_rotulo_vinculo(self.sessao, self.destino)}:** {texto_contra}"

    async def selecionar(self, interaction):
        escopo = set(self.paginas[self.pagina])
        valores = set(interaction.data.get("values", []))
        self.selecionados = [nome for nome in self.selecionados if nome not in escopo]
        self.selecionados.extend(nome for nome in self.paginas[self.pagina] if nome in valores)
        texto = (
            f"{self.resumo_status()}\n"
            f"Remover: **{', '.join(self.selecionados) or '--'}**"
        )
        await interaction.response.edit_message(
            embed=embed_painel(_titulo_limpeza(self.destino), texto),
            view=LimparContramagiasView(
                self.usuario_id, self.sessao, self.selecionados, self.pagina, self.destino
            ),
        )

    async def pagina_anterior(self, interaction):
        await self.ir_para_pagina(interaction, self.pagina - 1)

    async def proxima_pagina(self, interaction):
        await self.ir_para_pagina(interaction, self.pagina + 1)

    async def ir_para_pagina(self, interaction, pagina):
        view = LimparContramagiasView(
            self.usuario_id, self.sessao, self.selecionados, pagina, self.destino
        )
        texto = (
            f"{view.resumo_status()}\n"
            f"Remover: **{', '.join(self.selecionados) or '--'}**\n"
            f"Página {view.pagina + 1}/{len(view.paginas)}."
        )
        await interaction.response.edit_message(
            embed=embed_painel(_titulo_limpeza(self.destino), texto), view=view
        )

    async def confirmar(self, interaction):
        removidos = set(self.selecionados)
        restantes = [
            nome for nome in _nomes_contramagia(self.sessao.perfil, self.destino)
            if nome not in removidos
        ]
        _guardar_nomes_vinculo(self.sessao.perfil, self.destino, restantes)
        self.sessao.perfil = normalizar_perfil(self.sessao.perfil)
        self.sessao.salvar_rascunho()
        await abrir_etapa(interaction, self.usuario_id, self.sessao, "defesa")

    async def voltar(self, interaction):
        await abrir_etapa(interaction, self.usuario_id, self.sessao, "defesa")


class DetalhesDefesaModal(discord.ui.Modal, title="Detalhes da defesa"):
    def __init__(self, usuario_id, sessao):
        super().__init__()
        self.usuario_id, self.sessao = usuario_id, sessao
        defesa = sessao.perfil.get("defesa", {})
        self.ocasioes = discord.ui.TextInput(
            label="Ataques que bloqueia (Obrigatório)",
            style=discord.TextStyle.paragraph,
            default=", ".join(defesa.get("propriedades", [])) or defesa.get("ocasioes", ""),
            placeholder="Ex.: lampejos, fogo ou dano corpóreo.",
            max_length=900,
        )
        self.ajuste = discord.ui.TextInput(
            label="Aumento de CD se for reação (Opcional)",
            required=False,
            default=str(defesa.get("ajuste_cd_reacao", 0)),
            placeholder="Ex.: 4; use 0 se não houver aumento.",
        )
        self.add_item(self.ocasioes)
        self.add_item(self.ajuste)

    async def on_submit(self,interaction):
        try:
            ajuste=int(str(self.ajuste).strip() or 0)
        except ValueError:
            await interaction.response.send_message("O aumento de CD precisa ser um número inteiro.",ephemeral=True);return
        propriedades=[item.strip() for item in str(self.ocasioes).split(",") if item.strip()]
        self.sessao.perfil["defesa"].update({"ajuste_cd_reacao":ajuste,"ocasioes":str(self.ocasioes).strip(),"propriedades":propriedades})
        self.sessao.salvar_rascunho()
        await abrir_etapa(interaction, self.usuario_id, self.sessao, "defesa")


class DescricaoFeiticoModal(discord.ui.Modal, title="Descrição"):
    def __init__(self,usuario_id,sessao):
        super().__init__();self.usuario_id,self.sessao=usuario_id,sessao
        self.texto=discord.ui.TextInput(label="Descrição narrativa (Obrigatório)",style=discord.TextStyle.paragraph,default=sessao.descricao,placeholder="A narração do feitiço. Frases de regra ficam em linha própria, entre **asteriscos**.",max_length=4000)
        self.add_item(self.texto)
    async def on_submit(self,interaction):
        self.sessao.descricao=str(self.texto).strip();self.sessao.salvar_rascunho();await abrir_painel(interaction, self.usuario_id, self.sessao)


class RevisarFeiticos(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="revisar-feiticos", description="Revisa as mecânicas de combate das fichas de feitiço.")
    @app_commands.default_permissions(manage_guild=True)
    async def revisar_feiticos(self, interaction: discord.Interaction) -> None:
        if not interaction.permissions.manage_guild:
            await interaction.response.send_message("Somente a moderação pode revisar a biblioteca de feitiços.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=embed_painel("Revisar feitiços", "Escolha uma categoria. O progresso é salvo por ficha."),
            view=CategoriasRevisaoView(interaction.user.id),
            ephemeral=True,
        )
