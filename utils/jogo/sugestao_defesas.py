"""Sugere quais defesas do sistema bloqueiam um feitiço, e por quê.

A tabela resume o que a ficha de cada defesa diz que ela segura. O resultado é só
uma sugestão: quem revisa confirma cada uma.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from utils.geral.biblioteca import normalizar_rotulo
from utils.jogo.feiticos_combate import alvo_reage, normalizar_perfil

TIPOS_HOSTIS = {"Dano", "Debuff", "Controle"}
TIPOS_PACIFICOS = {"Cura", "Proteção", "Buff", "Utilidade"}
ROMANOS = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7}


@dataclass(frozen=True)
class Ataque:
    """O que importa em um feitiço para saber quais defesas o seguram."""

    nome: str
    grau: int = 0
    duelo: bool = False
    lampejo: bool = False
    direto: bool = False
    impacto: bool = False
    azaracao: bool = False
    trevas: bool = False
    maldicao: bool = False
    imperdoavel: bool = False
    fogo: bool = False
    corporeo: bool = False
    corrosivo: bool = False
    destrutivo: bool = False
    transfiguracao: bool = False
    runico: bool = False
    # A pasta é de Transfiguração, mas o texto não conta uma mudança no alvo.
    talvez_transfiguracao: bool = False
    espirito: bool = False
    alma: bool = False


@dataclass(frozen=True)
class Sugestao:
    nome: str
    motivo: str
    # False quando a ficha deixa dúvida e a decisão é do mestre.
    certa: bool = True


def grau_do_feitico(texto: str) -> int:
    """Lê "Intermediário Ⅳ" ou "Avançado VII"; devolve 0 se não houver grau."""
    encontrado = re.search(r"\b(VII|VI|IV|V|III|II|I)\b", unicodedata.normalize("NFKC", texto))
    return ROMANOS[encontrado.group()] if encontrado else 0


def eh_hostil(perfil_original: dict[str, Any], pasta: str = "") -> bool:
    """Diz se o feitiço atinge alguém que gostaria de se defender."""
    perfil = normalizar_perfil(perfil_original)
    tipos = set(perfil["tipos"])
    if "Proteção" in tipos or not tipos - TIPOS_PACIFICOS:
        return False
    if tipos & TIPOS_HOSTIS or _partes(pasta)[:1] == ["trevas"]:
        return True
    testes = set(perfil["respostas"]) - {"Nenhuma", "Contra-feitiço"}
    return bool(testes) and alvo_reage(perfil)


def _partes(pasta: str) -> list[str]:
    return [normalizar_rotulo(parte) for parte in pasta.split("/")]


def analisar_ataque(
    nome: str, pasta: str, grau: str, descricao: str, perfil_original: dict[str, Any]
) -> Ataque:
    """Junta o que foi escolhido na revisão com o que a descrição conta."""
    perfil = normalizar_perfil(perfil_original)
    partes = _partes(pasta)
    danos = f"{perfil['dano'].get('tipo_inicial', '')} {perfil['dano'].get('tipo_sustentado', '')}"
    texto = normalizar_rotulo(f"{descricao} {danos}")
    usos = normalizar_rotulo(" ".join(uso["texto"] for uso in perfil["usos"]))

    def fala_em(padrao: str) -> bool:
        return bool(re.search(rf"\b(?:{padrao})", texto))

    mira = perfil["mira"]
    duelo = partes[0] == "duelos"
    transfigura = fala_em(
        r"transfigur|deform|transforma (?:completamente )?(?:o alvo|a vitima)"
        r"|faz com que um animal ou pessoa aumente"
    ) or (
        partes[0] == "transfiguracao"
        and ("Transformação" in perfil["tipos"] or fala_em(r"transforma"))
    )
    lampejo = mira == "Lampejo" or (not mira and fala_em(r"lampejos?\b"))
    return Ataque(
        nome=normalizar_rotulo(nome),
        grau=grau_do_feitico(grau),
        duelo=duelo,
        lampejo=lampejo,
        direto=lampejo or mira == "Campo de Visão" or (duelo and not mira),
        # "Impacto" é só o dano concussivo; "resistência a dano concussivo" não conta.
        impacto="concussiv" in normalizar_rotulo(danos)
        or "de dano concussiv" in f"{texto} {usos}",
        azaracao=fala_em(r"azarac") or "azaracao" in normalizar_rotulo(nome),
        trevas=partes[0] == "trevas",
        maldicao="maldicoes" in partes,
        imperdoavel="imperdoaveis" in partes,
        fogo=fala_em(r"(?<!terra, )(?<!terra )fogo|(?<!sem produzir )chamas?\b|flamejant|igne[oa]|incendi|labareda"),
        corporeo=fala_em(
            r"(?<!cortar )cordas\b(?! vocais)|correntes\b(?! de ar)|flechas?\b|estacas?\b|espinhos"
            r"|laminas? de|(?<!em )pedras?\b|glacia|gelo\b|(?<!como )serpentes?\b|passaros"
            r"|martelos?\b|projeteis|projetil|objetos? (?:lancad|arremessad|contra)"
        ) and not fala_em(r"sem impacto fisico"),
        corrosivo=fala_em(r"acid[oa]s?\b|corrosiv|viscos"),
        destrutivo=fala_em(r"explo|destrutiv|dilacer|devast"),
        transfiguracao=transfigura,
        talvez_transfiguracao=partes[0] == "transfiguracao" and not transfigura,
        runico=fala_em(r"runas?\b|runic"),
        espirito=fala_em(
            r"possess|possuid|dominio (?:mental|espiritual|total)|dominad[oa]s?\b"
            r"|controle (?:mental|total)(?! sobre as raizes)"
            r"|controla(?:r)? (?:a mente|o corpo|as acoes)|aprision\w* (?:a|sua) consciencia"
        ),
        alma=fala_em(r"alma\b"),
    )


Regra = Callable[[Ataque], "tuple[str, bool] | None"]


def _se(condicao: Callable[[Ataque], bool], motivo: str) -> Regra:
    return lambda ataque: (motivo, True) if condicao(ataque) else None


def _repellium(ataque: Ataque) -> tuple[str, bool] | None:
    if 1 <= ataque.grau <= 2:
        return "Reflete feitiços Básicos Ⅰ e Ⅱ", True
    if 3 <= ataque.grau <= 4:
        return f"Só com +{4 * (ataque.grau - 2)} na CD, pelo grau deste feitiço", False
    return None


def _horribilis(ataque: Ataque) -> tuple[str, bool] | None:
    if ataque.imperdoavel or (ataque.maldicao and ataque.grau >= 6):
        return "Protege contra maldições avançadas e imperdoáveis", True
    if ataque.maldicao:
        return "É para maldições avançadas, e esta tem grau menor", False
    return None


def _fianto_duri(ataque: Ataque) -> tuple[str, bool] | None:
    for vale, motivo in (
        (ataque.lampejo, "Protege contra lampejos hostis"),
        (ataque.azaracao, "Protege contra azarações"),
        (ataque.trevas, "Protege contra Artes das Trevas"),
    ):
        if vale:
            return motivo, True
    return None


def _protego_circeu(ataque: Ataque) -> tuple[str, bool] | None:
    if ataque.transfiguracao:
        return "Protege contra efeitos transfiguratórios", True
    if ataque.talvez_transfiguracao:
        return "Só se este feitiço alterar o corpo ou a forma do alvo", False
    return None


def _anima_praesidium(ataque: Ataque) -> tuple[str, bool] | None:
    if ataque.espirito:
        return "Protege contra possessão e domínio espiritual", True
    return ("A ficha dela não cita dano à alma", False) if ataque.alma else None


REGRAS: dict[str, Regra] = {
    "Deffensio": _se(lambda a: 1 <= a.grau <= 2, "Defende ataques de grau Ⅰ e Ⅱ"),
    "Repellium": _repellium,
    "Repellere Basiorum": _se(
        lambda a: 1 <= a.grau <= 2 and (a.azaracao or (a.direto and a.impacto)),
        "Bloqueia azarações simples e dano concussivo direto",
    ),
    "Specullum": _se(
        lambda a: 1 <= a.grau <= 2 and a.direto and a.impacto, "Desvia feitiços básicos de dano concussivo"
    ),
    # Só a categoria Duelos, mesmo que outro feitiço também seja um lampejo.
    "Protego": _se(
        lambda a: a.duelo and a.direto, "Segura feitiços de duelo lançados diretamente"
    ),
    "Salvio Hexia": _se(
        lambda a: a.lampejo and 1 <= a.grau <= 5, "Impede lampejos até Intermediário Ⅴ"
    ),
    "Protego Totalum": _se(lambda a: a.direto, "Impede feitiços de atravessar a área"),
    "Deflecto": _se(lambda a: a.lampejo and 3 <= a.grau <= 5, "Desvia lampejos intermediários"),
    "Impedimenta Trevolli": _se(lambda a: a.lampejo, "Faz o lampejo ricochetear"),
    "Redderio": _se(lambda a: a.lampejo or a.azaracao, "Absorve lampejos de ataque e azarações"),
    "Protego Maxima Fianto Duri Repello Inimigotum": _se(
        lambda a: a.lampejo, "Barreira contra lampejos hostis"
    ),
    "Nollove": _se(lambda a: a.lampejo, "Redireciona ou dissipa lampejos hostis"),
    "Specullum Duo": _se(lambda a: a.lampejo, "Devolve o lampejo com o dobro da força"),
    "Fianto Duri": _fianto_duri,
    "Aequora Teggo": _se(lambda a: a.fogo, "Protege contra feitiços elementares de fogo"),
    "Protego Circeu": _protego_circeu,
    "Protego Runar": _se(lambda a: a.runico, "Protege contra efeitos rúnicos"),
    "Protego Horribilis": _horribilis,
    "Anima Praesidium": _anima_praesidium,
    "Repello": _se(lambda a: a.corporeo, "Desmaterializa feitiços corpóreos"),
    "Repello Inimigotum": _se(lambda a: a.corporeo, "Protege contra objetos lançados"),
    "Óbice Glacies": _se(
        lambda a: a.corporeo and not a.destrutivo and not a.fogo, "Barreira contra corpóreos"
    ),
    "Arglacies Primordium": lambda a: (
        ("A armadura resiste a ameaças físicas", False) if a.corporeo else None
    ),
    "Impervius": lambda a: (
        ("Só reduz à metade ácidos e feitiços corrosivos", False) if a.corrosivo else None
    ),
    "Expecto Slave": _se(lambda a: True, "É imune a feitiços hostis, menos Avada Kedavra"),
    "Úmero Miratta": lambda a: (
        ("Só devolve 1/4 do efeito, sem anular o ataque", False) if a.direto else None
    ),
}
# "Não pode ser detida por escudos mágicos comuns": só valem as que a citam.
REGRAS_AVADA: dict[str, tuple[str, bool]] = {
    "Vital Reflectus": ("Feito contra Avada Kedavra", True),
    "Hiciello": ("Detém Avada se quem lança tem Plenitude em DCAT", True),
}
NOMES_DE_DEFESAS = {
    # Impervius só reduz o dano de ácidos; não segura um feitiço.
    normalizar_rotulo(nome) for nome in (*REGRAS, *REGRAS_AVADA) if nome != "Impervius"
}
# Agem sobre criaturas, escudos ou palavras: quase nunca há um bruxo se defendendo.
ALVO_ESPECIFICO = (
    "arania exumai", "bestia recedere", "espantamus", "expecto exumai", "expecto malignus",
    "finite patronum", "fragmentum", "inferi quies", "lumos maxima", "repello trouxatum", "tabu",
)
# Limites que valem mesmo que, em "Ataques que bloqueia", esteja só "lampejos".
LIMITES: dict[str, Callable[[Ataque], bool]] = {
    "protego": lambda ataque: ataque.duelo,
    "salvio hexia": lambda ataque: ataque.grau <= 5,
}
# Palavras que, em "Ataques que bloqueia", ligam uma defesa revisada a um tipo de ataque.
PALAVRAS = (
    ("lampejo", "lampejo"), ("azarac", "azaracao"), ("trevas", "trevas"),
    ("maldic", "maldicao"), ("fogo", "fogo"), ("igne", "fogo"), (r"(?<!in)corpore", "corporeo"),
    ("transfigura", "transfiguracao"), ("runic", "runico"), ("possess", "espirito"),
    ("duelo", "duelo"),
)


def sugerir_defesas(
    ataque: Ataque,
    nomes_existentes: Iterable[str],
    propriedades: Mapping[str, Iterable[str]] | None = None,
) -> list[Sugestao]:
    """Devolve as defesas cabíveis, primeiro as que a ficha confirma.

    ``propriedades`` traz, das defesas já revisadas, o que foi escrito em "Ataques que
    bloqueia"; assim uma defesa nova também é sugerida sem mudar a tabela.
    """
    existentes = {normalizar_rotulo(nome): nome for nome in nomes_existentes}
    existentes.pop(ataque.nome, None)
    avada = ataque.nome == "avada kedavra"
    achadas: dict[str, Sugestao] = {}
    for nome, regra in (REGRAS_AVADA if avada else REGRAS).items():
        chave = normalizar_rotulo(nome)
        resultado = regra if isinstance(regra, tuple) else regra(ataque)
        if resultado and chave in existentes:
            achadas[chave] = Sugestao(existentes[chave], *resultado)
    for nome, valores in ({} if avada else propriedades or {}).items():
        chave = normalizar_rotulo(nome)
        if chave not in existentes or (chave in achadas and achadas[chave].certa):
            continue
        if chave in LIMITES and not LIMITES[chave](ataque):
            continue
        for valor in valores:
            escrito = normalizar_rotulo(valor)
            if any(re.search(palavra, escrito) and getattr(ataque, traco) for palavra, traco in PALAVRAS):
                achadas[chave] = Sugestao(
                    existentes[chave], f"Você escreveu que ela bloqueia {valor.strip()}"
                )
                break
    if ataque.nome.startswith(ALVO_ESPECIFICO):
        achadas = {
            chave: Sugestao(item.nome, "Só se o alvo for um bruxo se defendendo", False)
            for chave, item in achadas.items()
        }
    return sorted(achadas.values(), key=lambda item: not item.certa)
