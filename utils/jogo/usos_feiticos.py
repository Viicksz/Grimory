"""Feitiços com mais de um uso: cada uso tem nome, CD e a frase que diz o que ele faz."""

from __future__ import annotations

import re
from copy import deepcopy

from utils.geral.biblioteca import EntradaBiblioteca, normalizar_rotulo
from utils.jogo.feiticos_combate import (
    normalizar_perfil,
    perfil_vazio,
    texto_simples,
    usos_ja_dizem,
)
from utils.jogo.leitura_feiticos import ler_mecanicas, ler_usos

SEPARADOR_USO = " — "
ANOS = ("1º Ano", "2º Ano", "3º Ano", "4º Ano", "5º Ano", "6º Ano", "7º Ano", "+18y")
# O que cada uso decide sozinho; o resto (mira, alcance, ação...) vem do feitiço.
MECANICAS_DO_USO = ("dano", "cura", "protecao", "efeito_combate")


def nome_base(nome: str) -> str:
    return nome.partition(SEPARADOR_USO)[0]


def usos_do_feitico(entrada: EntradaBiblioteca) -> list[dict[str, str]]:
    perfil = getattr(entrada, "perfil_combate", None)
    if perfil:
        return list(perfil.get("usos", []))
    return ler_usos(entrada.descricao)


def entender_uso(uso: dict[str, str]) -> str:
    """Resume, para quem revisa, o que o combate vai aplicar neste uso."""
    achados = ler_mecanicas(f"**{uso['texto']}**")[1]
    return ", ".join(achados) or "sem valores automáticos; o mestre aplica"


def _tabela_com_cd(tabela: str, cd: str) -> str:
    if not cd:
        return tabela
    if not cd.startswith(("+", "-")):
        return "\n".join(f"{ano}: {cd}+" for ano in ANOS)
    linhas = []
    for linha in tabela.splitlines():
        ano, separador, valor = linha.partition(":")
        linhas.append(
            ano + separador
            + re.sub(r"\d+", lambda numero: str(int(numero.group()) + int(cd)), valor, count=1)
        )
    return "\n".join(linhas)


def _descricao_do_uso(descricao: str, usos: list[dict[str, str]], uso: dict[str, str] | None) -> str:
    """Tira da ficha as frases dos outros usos e garante a do uso escolhido."""
    outros = [texto_simples(item["texto"]) for item in usos if item is not uso]
    linhas = [
        linha for linha in descricao.splitlines()
        if not any(texto in texto_simples(linha) for texto in outros)
        and not (
            # Uma frase antiga que junta os usos confundiria quem escolheu só um.
            uso is not None
            and linha.strip().startswith(("*", "_"))
            and texto_simples(uso["texto"]) not in texto_simples(linha)
            and usos_ja_dizem(linha, usos)
        )
    ]
    if uso is not None and texto_simples(uso["texto"]) not in texto_simples("\n".join(linhas)):
        linhas.append(f"**{uso['texto']}**")
    return "\n".join(linhas).strip()


def entrada_do_uso(entrada: EntradaBiblioteca, nome_uso: str) -> EntradaBiblioteca | None:
    """Devolve a ficha como se o feitiço só tivesse o uso escolhido."""
    usos = usos_do_feitico(entrada)
    chave = normalizar_rotulo(nome_uso)
    uso = next((item for item in usos if normalizar_rotulo(item["nome"]) == chave), None)
    if uso is None:
        return None
    if entrada.perfil_combate:
        perfil = normalizar_perfil(entrada.perfil_combate)
    else:
        perfil = ler_mecanicas(_descricao_do_uso(entrada.descricao, usos, None))[0]
        perfil["estado"] = "lido"
        perfil["tipo_acao"] = perfil.get("tipo_acao") or "Padrão"
        if "lampejo" in normalizar_rotulo(entrada.descricao):
            perfil["mira"] = "Lampejo"
    lido = ler_mecanicas(f"**{uso['texto']}**")[0]
    vazio = perfil_vazio()
    for campo in MECANICAS_DO_USO:
        perfil[campo] = deepcopy(lido.get(campo) or vazio[campo])
    perfil["tipos"] = list(lido["tipos"]) or ["Utilidade"]
    if lido["duracao"]["unidade"]:
        perfil["duracao"] = lido["duracao"]
    if lido["alvo"]:
        perfil["alvo"] = lido["alvo"]
    testes = [item for item in lido["respostas"] if item != "Contra-feitiço"]
    if testes:
        perfil["respostas"] = testes + [
            item for item in perfil["respostas"] if item == "Contra-feitiço"
        ]
        perfil["quem_reage"] = lido["quem_reage"]
        perfil["detalhes_resposta"] = lido["detalhes_resposta"]
    perfil["usos"] = []

    campos = dict(entrada.campos)
    rotulo = next(
        (chave for chave in campos if normalizar_rotulo(chave) == "dificuldade por ano"),
        "Dificuldade por ano",
    )
    campos[rotulo] = _tabela_com_cd(campos.get(rotulo, ""), uso.get("cd", ""))
    return EntradaBiblioteca(
        f"{entrada.titulo}{SEPARADOR_USO}{uso['nome']}",
        _descricao_do_uso(entrada.descricao, usos, uso),
        campos,
        perfil,
    )
