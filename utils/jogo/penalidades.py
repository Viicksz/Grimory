"""Transforma as penalidades escritas nos feitiços em números para as rolagens.

Só vale o que está escrito. Uma regra que não diz o número ou onde ele se
aplica continua aparecendo no painel, para o mestre decidir.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from utils.fichas.fichas import ATRIBUTOS, ATRIBUTOS_POR_PERICIA, PERICIAS

VALOR = r"(\d+d\d+(?:\s*\+\s*\d+)?|\d+)"
GATILHO = re.compile(
    rf"\b(?P<desvantagem>desvantagem)\b"
    rf"|\b(?:debuff|penalidade)\s+(?:de\s+)?(?:um\s+)?[-−]?{VALOR}"
    rf"|(?<!\w)[-−]{VALOR}(?=\s+(?:em|nas?|nos?|para)\b)",
    re.IGNORECASE,
)
# Palavras comuns que também são perícias só contam com inicial maiúscula.
PERICIAS_AMBIGUAS = {"Luta", "Crime", "Sorte", "Artes", "Ciência", "Montar"}


@dataclass(frozen=True)
class Penalidade:
    valor: str  # "desvantagem", um número ou dados como "1d4+1"
    onde: frozenset[str]


@dataclass(frozen=True)
class Rolagem:
    dado: int
    ajuste: int
    detalhe: str


def _onde_se_aplica(trecho: str) -> frozenset[str]:
    onde: set[str] = set()
    visao = re.search(r"\bvisão\b", trecho, re.IGNORECASE)
    if re.search(r"\b(?:todas (?:as )?(?:suas )?|em suas )ações\b(?! de movimento)", trecho, re.IGNORECASE):
        # Ataques, esquivas e defesas dependem da visão; magias em geral, não.
        onde |= {"ataque", "Pontaria", "defesa"} if visao else {"acao"}
    if re.search(r"\bataques\b|\bjogadas? de ataque\b", trecho, re.IGNORECASE):
        onde.add("ataque")
    if re.search(r"\bfeitiços verbais\b", trecho, re.IGNORECASE):
        onde.add("feitico")
    if re.search(r"\breaç(?:ão|ões)\b", trecho, re.IGNORECASE):
        onde.add("defesa" if visao else "reacao")
    if re.search(r"\bdefesas?\b", trecho, re.IGNORECASE):
        onde.add("defesa")
    if re.search(r"\besquivas?\b", trecho, re.IGNORECASE):
        onde.add("Esquiva")
    for nome in PERICIAS:
        marcas = 0 if nome in PERICIAS_AMBIGUAS else re.IGNORECASE
        if re.search(rf"\b{nome}\b", trecho, marcas):
            onde.add(nome)
    for nome in ATRIBUTOS:
        if re.search(rf"\b{nome}\b", trecho, re.IGNORECASE):
            onde.add(nome)
            if re.search(rf"\bbaseados em {nome}\b", trecho, re.IGNORECASE):
                onde.add(f"base:{nome}")
    return frozenset(onde)


def ler_penalidades(regra: str) -> list[Penalidade]:
    if re.match(r"\s*a cada ação\b", regra, re.IGNORECASE):
        # Depende de um teste a cada ação; não vale para toda rolagem.
        return []
    penalidades = []
    gatilhos = list(GATILHO.finditer(regra))
    for indice, gatilho in enumerate(gatilhos):
        fim = gatilhos[indice + 1].start() if indice + 1 < len(gatilhos) else len(regra)
        # A frase acaba no ponto; um bônus como "e +3 de dano" é outra regra.
        trecho = re.split(r"[.;]|\s\+\d", regra[gatilho.end():fim])[0]
        onde = _onde_se_aplica(trecho)
        if onde:
            valor = next(
                (grupo for grupo in gatilho.groups()[1:] if grupo), "desvantagem"
            )
            penalidades.append(Penalidade(re.sub(r"\s+", "", valor), onde))
    return penalidades


def impedimento(participante: Any) -> str:
    """Diz por que a pessoa não pode agir, ou devolve um texto vazio."""
    for efeito in participante.efeitos:
        if efeito["tipo"] == "condicao" and _impede_agir(efeito):
            return f"{efeito.get('condicao') or 'Impedimento'} por {efeito['nome']}"
    return ""


def _impede_agir(efeito: dict[str, Any]) -> bool:
    texto = f"{efeito.get('condicao', '')}. {efeito.get('texto', '')}"
    return bool(
        re.match(r"\s*(?:incapaz de agir|inconsciente|paralisad[oa])\b", texto, re.IGNORECASE)
        or re.search(
            r"\b(?:incapaz de (?:agir|realizar qualquer ação)|não (?:pode|consegue) agir)\b",
            texto, re.IGNORECASE,
        )
    )


def _penalidades_ativas(participante: Any, situacao: set[str]) -> list[tuple[str, str]]:
    ativas = []
    for efeito in participante.efeitos:
        if efeito["tipo"] != "condicao":
            continue
        regra = str(efeito.get("texto", ""))
        if _impede_agir(efeito) and re.match(r"\s*em caso de falha\b", regra, re.IGNORECASE):
            # É a penalidade de quem se soltou antes da hora, não a do efeito principal.
            continue
        for penalidade in ler_penalidades(regra):
            onde = penalidade.onde
            if getattr(participante, "magia_nao_verbal", False):
                # "feitico" vem de "feitiços verbais", e este será lançado sem falar.
                onde = onde - {"feitico"}
            if onde & situacao:
                ativas.append((penalidade.valor, efeito["nome"]))
    return ativas


def situacao_do_teste(nome: str) -> set[str]:
    """Situação de um teste de perícia ou atributo; aceita nomes como ``Luta 2``."""
    base = re.sub(r"\s+\d+$", "", nome)
    indice = re.search(r"\s(\d+)$", nome)
    situacao = {base}
    if base in ATRIBUTOS:
        situacao.add(f"base:{base}")
    atributos = ATRIBUTOS_POR_PERICIA.get(base, ())
    if indice and int(indice.group(1)) <= len(atributos):
        atributos = (atributos[int(indice.group(1)) - 1],)
    return situacao | {f"base:{atributo}" for atributo in atributos}


def situacao_da_reacao(nome: str, pericia: str) -> set[str]:
    situacao = situacao_do_teste(pericia)
    if nome.startswith("Resistência"):
        # Resistir a um feitiço é um teste, não uma ação da pessoa.
        return situacao
    return situacao | {nome, "acao", "reacao", "defesa"}


def rolar_d20(
    participante: Any,
    bonus: int,
    situacao: Iterable[str],
    rolar: Callable[[int, int], int] | None = None,
) -> Rolagem:
    """Rola o d20 já com as penalidades dos efeitos ativos e conta o que foi aplicado."""
    gerador = rolar or random.randint
    ativas = _penalidades_ativas(participante, set(situacao))
    dado = int(gerador(1, 20))
    detalhes = []
    desvantagens = [origem for valor, origem in ativas if valor == "desvantagem"]
    if desvantagens:
        # Mais de uma desvantagem não rola mais dados.
        dados = (dado, int(gerador(1, 20)))
        dado = min(dados)
        detalhes.append(f"desvantagem por {desvantagens[0]}, dados {dados[0]} e {dados[1]}")
    ajuste = 0
    for valor, origem in ativas:
        if valor == "desvantagem":
            continue
        partes = re.fullmatch(r"(?:(\d+)d(\d+)\+?)?(\d*)", valor)
        perda = int(partes.group(3) or 0) + sum(
            int(gerador(1, int(partes.group(2)))) for _ in range(int(partes.group(1) or 0))
        )
        ajuste -= perda
        detalhes.append(f"-{perda} por {origem}" + (f" ({valor})" if "d" in valor else ""))
    texto = f"d20 {dado} {bonus:+d}"
    if detalhes:
        texto += "; " + "; ".join(detalhes)
    return Rolagem(dado, ajuste, texto)


def lembrete_externo(participante: Any, situacao: Iterable[str]) -> str:
    """Em rolagem externa o total já vem pronto; só lembra o que deveria estar nele."""
    ativas = _penalidades_ativas(participante, set(situacao))
    if not ativas:
        return ""
    textos = [
        f"desvantagem por {origem}" if valor == "desvantagem" else f"-{valor} por {origem}"
        for valor, origem in ativas
    ]
    return "Confira se o total já inclui: " + "; ".join(textos)
