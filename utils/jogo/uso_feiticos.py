"""Interpreta o perfil dos feitiços dentro do combate: cura, barreiras, efeitos e sugestões."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from utils.jogo.combate import (
    Combate,
    EventoCombate,
    ParticipanteCombate,
    alterar_recursos,
    aplicar_efeito,
    barreiras_ativas,
    extrair_expressao_dano,
    rolar_valor,
)
from utils.jogo.leitura_feiticos import ler_mecanicas
from utils.jogo.usos_feiticos import nome_base

TIPOS_FAVORAVEIS = {"Cura", "Proteção", "Buff"}
TIPOS_HOSTIS = {"Dano", "Debuff", "Controle"}
CHANCE_MINIMA_SUGESTAO = 0.25


def perfil_de_combate(entrada: Any) -> tuple[dict[str, Any], bool]:
    """Devolve o perfil do feitiço e se ele já foi revisado.

    Sem revisão, usa somente o que a própria ficha deixa claro.
    """
    perfil = getattr(entrada, "perfil_combate", None)
    if perfil:
        return perfil, perfil.get("estado") != "lido"
    return ler_mecanicas(entrada.descricao)[0], False


def so_no_conjurador(perfil: dict[str, Any]) -> bool:
    return "Pessoal" in {perfil.get("alcance"), perfil.get("mira")}


def publico_do_feitico(perfil: dict[str, Any]) -> str:
    """Diz em quem o feitiço pode ser usado: proprio, aliados, adversarios ou todos."""
    tipos = set(perfil.get("tipos", []))
    if tipos & TIPOS_FAVORAVEIS and not tipos & TIPOS_HOSTIS:
        return "proprio" if so_no_conjurador(perfil) else "aliados"
    if tipos & TIPOS_HOSTIS and not tipos & (TIPOS_FAVORAVEIS | {"Utilidade"}):
        return "adversarios"
    return "todos"


def atinge_varios(perfil: dict[str, Any]) -> bool:
    return perfil.get("alvo") in {"Área", "Múltiplos"}


def exige_reacao(
    perfil: dict[str, Any], conjurador: ParticipanteCombate, alvo: ParticipanteCombate
) -> bool:
    """Em área, o que faz mal pede reação de qualquer um, inclusive de aliados."""
    tipos = set(perfil.get("tipos", []))
    if tipos & TIPOS_HOSTIS:
        return True
    return alvo.equipe != conjurador.equipe and not tipos & TIPOS_FAVORAVEIS


def alvos_do_feitico(
    combate: Combate, conjurador: ParticipanteCombate, perfil: dict[str, Any]
) -> list[ParticipanteCombate]:
    publico = publico_do_feitico(perfil)
    vivos = [item for item in combate.participantes if item.vivo]
    aliados = [item for item in vivos if item.equipe == conjurador.equipe]
    adversarios = [item for item in vivos if item.equipe != conjurador.equipe]
    if publico == "proprio":
        return [conjurador]
    if publico == "aliados":
        return aliados
    if publico == "adversarios":
        return adversarios
    return adversarios + aliados


def rolar_cura(
    formula: str,
    bonus_medicina: int,
    rolar: Callable[[int, int], int] | None = None,
) -> tuple[int, str]:
    """Rola fórmulas como ``2d6+4+med de cura``, somando a Medicina do conjurador."""
    gerador = rolar or random.randint
    texto = formula.casefold()
    total = 0
    partes: list[str] = []
    for quantidade, faces in re.findall(r"(\d+)d(\d+)", texto):
        dados = [int(gerador(1, int(faces))) for _ in range(min(int(quantidade), 100))]
        total += sum(dados)
        partes.append(f"dados {dados}")
    fixos = re.sub(r"\d+d\d+", "", texto)
    for sinal, numero in re.findall(r"([+-]?)\s*(\d+)", fixos):
        valor = -int(numero) if sinal == "-" else int(numero)
        total += valor
        partes.append(f"{valor:+d}")
    if re.search(r"\bmed", texto):
        total += bonus_medicina
        partes.append(f"Medicina {bonus_medicina:+d}")
    if not partes:
        raise ValueError("A fórmula de cura não possui dados nem números.")
    return max(0, total), " ".join(partes)


def _rodadas(perfil: dict[str, Any], rolar) -> int:
    """Converte a duração em rodadas; zero significa sem contagem."""
    duracao = perfil.get("duracao", {})
    if duracao.get("unidade") not in {"Turno", "Rodada"}:
        return 0
    return rolar_valor(str(duracao.get("valor", "")), rolar)


def aplicar_feitico(
    combate: Combate,
    conjurador_id: str,
    alvo_id: str,
    nome: str,
    perfil: dict[str, Any],
    bonus_medicina: int = 0,
    rolar: Callable[[int, int], int] | None = None,
) -> list[str]:
    """Aplica cura, barreira, condição e efeitos por rodada; o dano inicial fica à parte."""
    conjurador = combate.participante(conjurador_id)
    alvo = combate.participante(alvo_id)
    tipos = set(perfil.get("tipos", []))
    linhas: list[str] = []
    cura = perfil.get("cura", {})
    if "Cura" in tipos and cura.get("formula"):
        linhas.append(_aplicar_cura(combate, conjurador, alvo, nome, cura, bonus_medicina, rolar))

    rodadas = _rodadas(perfil, rolar)
    base = {
        "nome": nome,
        "conjurador_id": conjurador_id,
        "rodadas": rodadas,
        "sustentado": perfil.get("ativacao") == "Sustentada",
    }
    novos: list[dict[str, Any]] = []
    if "Cura" in tipos and cura.get("continua"):
        novos.append(
            {
                **base, "tipo": "cura", "valor": str(cura["continua"]).lstrip("+"),
                "rodadas": rolar_valor(str(cura.get("rodadas", "")), rolar) or rodadas,
            }
        )
    protecao = perfil.get("protecao", {})
    if "Proteção" in tipos and any(protecao.values()):
        pv = rolar_valor(str(protecao.get("pv", "")), rolar)
        texto = "; ".join(
            str(protecao[campo]) for campo in ("cobertura", "reducao") if protecao.get(campo)
        )
        novos.append(
            {
                **base, "tipo": "barreira" if pv else "condicao",
                "pv": pv, "pv_maximo": pv, "texto": texto,
            }
        )
    dano = perfil.get("dano", {})
    if "Dano" in tipos and dano.get("sustentado"):
        novos.append(
            {
                **base, "tipo": "dano", "valor": str(dano["sustentado"]).lstrip("+"),
                "texto": str(dano.get("tipo_sustentado", "")),
                # Dano "por turno sustentado" dura enquanto o conjurador sustentar.
                "sustentado": base["sustentado"] or not rodadas,
            }
        )
    efeito = perfil.get("efeito_combate", {})
    if tipos & {"Buff", "Debuff", "Controle"} and (efeito.get("condicao") or efeito.get("regra")):
        novos.append(
            {
                **base, "tipo": "condicao", "condicao": str(efeito.get("condicao", "")),
                "texto": str(efeito.get("regra", "")),
            }
        )
    if novos:
        acumulo = str(perfil.get("acumulo", ""))
        linhas.extend(aplicar_efeito(combate, alvo, novos, acumulo))
    return linhas


def _aplicar_cura(combate, conjurador, alvo, nome, cura, bonus_medicina, rolar) -> str:
    total, detalhe = rolar_cura(str(cura["formula"]), bonus_medicina, rolar)
    recurso = str(cura.get("recurso", "")).casefold()
    if re.search(r"\bph\b", recurso):
        anterior = alvo.ph_atual
        alterar_recursos(alvo, ph=alvo.ph_atual + total)
        recuperado, rotulo = alvo.ph_atual - anterior, "PH"
        situacao = f"{alvo.ph_atual}/{alvo.ph_maximo}"
    else:
        anterior = alvo.pv_atual
        alterar_recursos(alvo, pv=alvo.pv_atual + total)
        recuperado, rotulo = alvo.pv_atual - anterior, alvo.recurso_vida
        situacao = f"{alvo.pv_atual}/{alvo.pv_maximo}"
    combate.eventos.append(
        EventoCombate(
            tipo="cura",
            participante_id=conjurador.identificador,
            valor=recuperado,
            descricao=f"{conjurador.nome} recuperou {recuperado} {rotulo} de {alvo.nome} com {nome}.",
        )
    )
    return (
        f"💖 {alvo.nome} recuperou **{recuperado} {rotulo}** ({detalhe} = {total}) "
        f"e está com **{situacao}**."
    )


@dataclass(frozen=True)
class CandidatoFeitico:
    nome: str
    perfil: dict[str, Any]
    cd: int
    bonus: int

    @property
    def chance(self) -> float:
        """Chance de d20 + bônus alcançar a CD."""
        return min(1.0, max(0.0, (21 - self.cd + self.bonus) / 20))


@dataclass(frozen=True)
class SugestaoFeitico:
    nome: str
    grupo: str
    motivo: str


def media_da_expressao(texto: str) -> float:
    expressao = extrair_expressao_dano(texto)
    if not expressao:
        return 0.0
    quantidade, faces, modificador = re.fullmatch(
        r"(\d+)d(\d+)([+-]\d+)?", expressao, re.IGNORECASE
    ).groups()
    return int(quantidade) * (int(faces) + 1) / 2 + int(modificador or 0)


def _ferido(participante: ParticipanteCombate) -> bool:
    return participante.vivo and participante.pv_atual * 2 <= participante.pv_maximo


def sugerir_feiticos(
    combate: Combate,
    conjurador: ParticipanteCombate,
    candidatos: Iterable[CandidatoFeitico],
) -> list[SugestaoFeitico]:
    """Escolhe feitiços úteis para o momento, dos mais aos menos promissores."""
    candidatos = [
        item for item in candidatos
        if item.chance >= CHANCE_MINIMA_SUGESTAO
        and item.perfil.get("tipo_acao") != "Reação"
        and item.perfil.get("defesa", {}).get("momento") != "Reação"
    ]
    feridos = sorted(
        (
            item for item in combate.participantes
            if item.equipe == conjurador.equipe and _ferido(item)
        ),
        key=lambda item: item.pv_atual / max(1, item.pv_maximo),
    )

    def melhores(nota, limite: int) -> list[CandidatoFeitico]:
        notas = [(nota(item) * item.chance, item) for item in candidatos]
        notas = [par for par in notas if par[0] > 0]
        notas.sort(key=lambda par: (-par[0], par[1].nome.casefold()))
        # De um feitiço com vários usos, só o melhor uso entra na lista.
        por_feitico: dict[str, CandidatoFeitico] = {}
        for _, item in notas:
            por_feitico.setdefault(nome_base(item.nome), item)
        return list(por_feitico.values())[:limite]

    def chance(item: CandidatoFeitico) -> str:
        return f"{round(item.chance * 100)}% de chance"

    curas: list[SugestaoFeitico] = []
    if feridos:
        def nota_cura(item: CandidatoFeitico) -> float:
            cura = item.perfil.get("cura", {})
            if "Cura" not in item.perfil.get("tipos", []) or not cura.get("formula"):
                return 0.0
            if so_no_conjurador(item.perfil) and conjurador not in feridos:
                return 0.0
            return media_da_expressao(cura["formula"]) or 1.0

        for item in melhores(nota_cura, 3):
            alvo = conjurador if so_no_conjurador(item.perfil) else feridos[0]
            curas.append(
                SugestaoFeitico(
                    item.nome, "Cura",
                    f"{alvo.nome} está com {alvo.pv_atual}/{alvo.pv_maximo} • {chance(item)}",
                )
            )

    barreiras: list[SugestaoFeitico] = []
    if not barreiras_ativas(conjurador):
        def nota_barreira(item: CandidatoFeitico) -> float:
            if "Proteção" not in item.perfil.get("tipos", []):
                return 0.0
            numero = re.match(r"\d+", str(item.perfil.get("protecao", {}).get("pv", "")))
            return float(numero.group()) if numero else 0.0

        barreiras = [
            SugestaoFeitico(
                item.nome, "Barreira",
                f"Você está sem barreira • {item.perfil['protecao']['pv']} PV • {chance(item)}",
            )
            for item in melhores(nota_barreira, 3)
        ]

    danos = [
        SugestaoFeitico(
            item.nome, "Dano",
            f"Dano médio {media_da_expressao(item.perfil['dano']['inicial']):.0f} • {chance(item)}",
        )
        for item in melhores(
            lambda item: media_da_expressao(str(item.perfil.get("dano", {}).get("inicial", "")))
            if "Dano" in item.perfil.get("tipos", []) else 0.0,
            5,
        )
    ]
    controles = [
        SugestaoFeitico(
            item.nome, "Controle",
            f"Pode deixar o alvo: {item.perfil['efeito_combate']['condicao']} • {chance(item)}",
        )
        for item in melhores(
            lambda item: 1.0
            if set(item.perfil.get("tipos", [])) & {"Controle", "Debuff"}
            and item.perfil.get("efeito_combate", {}).get("condicao") else 0.0,
            4,
        )
    ]
    ordem = (
        (curas, barreiras, danos, controles)
        if _ferido(conjurador)
        else (curas, danos, controles, barreiras)
    )
    sugestoes: dict[str, SugestaoFeitico] = {}
    for grupo in ordem:
        for sugestao in grupo:
            sugestoes.setdefault(sugestao.nome, sugestao)
    return list(sugestoes.values())
