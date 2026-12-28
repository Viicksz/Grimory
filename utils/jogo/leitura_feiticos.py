"""Lê as regras que já estão escritas na descrição de um feitiço.

O resultado é só um ponto de partida para a revisão: quem revisa confere e
corrige. Na dúvida, nada é preenchido.
"""

from __future__ import annotations

import re
import textwrap
from typing import Any

from utils.jogo.feiticos_combate import normalizar_perfil

DADOS = r"\d+d\d+(?:\s*[+-]\s*\d+)?"
UNIDADES = {
    "turno": "Turno", "rodada": "Rodada", "minuto": "Minuto", "hora": "Hora", "dia": "Dia",
}
CONDICOES = (
    ("inconscien", "Inconsciente"),
    ("desmaia", "Inconsciente"),
    ("paralis", "Paralisado"),
    ("incapaz de agir", "Incapaz de agir"),
    ("incapaz de realizar qualquer ação", "Incapaz de agir"),
    ("cego", "Cego"),
    ("atordoa", "Atordoado"),
    ("impedido", "Impedido"),
    ("desarmad", "Desarmado"),
)
PENALIDADE = re.compile(
    r"\bdesvantagem\b|\bdebuff\b|\bpenalidade\b|\bsofre -\d|\brecebe -\d", re.IGNORECASE
)


def _regras(descricao: str) -> list[str]:
    """Devolve as linhas em negrito, que nas fichas guardam as regras."""
    regras = []
    for linha in descricao.splitlines():
        linha = linha.strip()
        if linha.startswith("**") and linha.endswith("**") and len(linha) > 4:
            regras.append(linha.strip("*").replace("__", "").strip())
    return regras


LINHA_DE_USO = re.compile(
    r"^\W*?(?P<cd>CD Base|[+]\s*\d+\s*CD|CD\s*:?\s*\d+)[*\s]*[:→]?[*\s]*(?P<texto>[^\W\d].+)$",
    re.IGNORECASE,
)


def ler_usos(descricao: str) -> list[dict[str, str]]:
    """Lê as fichas que listam um uso por linha, como ``+2 CD: Objetos médios...``."""
    usos: list[dict[str, str]] = []
    nomes: set[str] = set()
    for linha in descricao.splitlines():
        encontrado = LINHA_DE_USO.match(linha.strip())
        if encontrado is None:
            continue
        texto = re.sub(r"\*\*|__|`", "", encontrado.group("texto")).strip()
        numero = re.search(r"\d+", encontrado.group("cd"))
        cd = numero.group() if numero else ""
        if encontrado.group("cd").startswith("+"):
            cd = f"+{cd}"
        # O nome é o começo da frase, sem os exemplos e sem cortar palavras.
        inicio = re.split(r"[,:.(;`]", encontrado.group("texto").replace("*", ""))[0]
        nome = base = textwrap.shorten(inicio, 56, placeholder="...")
        repeticao = 2
        while nome.casefold() in nomes:
            nome, repeticao = f"{base} {repeticao}", repeticao + 1
        nomes.add(nome.casefold())
        usos.append({"nome": nome, "cd": cd, "texto": texto})
    if len(usos) > 1 and all(uso["cd"].startswith("+") for uso in usos):
        # A ficha só lista os aumentos; o uso com a CD normal também é uma escolha.
        usos.insert(0, {"nome": "Uso comum", "cd": "", "texto": "Uso comum, sem aumento de CD."})
    # Uma linha só é uma regra comum, não uma escolha. O menu do Discord aceita 25.
    return usos[:25] if len(usos) > 1 else []


def indicio_de_varios_usos(descricao: str) -> str:
    """Diz por que a ficha parece ter mais de um uso, ou nada."""
    if ler_usos(descricao):
        return "A ficha lista uma CD para cada uso"
    for regra in _regras(descricao):
        condicional = re.search(
            r"\bquando (?:usado|utilizado|lançado) (?!como reação)[^,.]*", regra, re.IGNORECASE
        )
        if condicional:
            return f"A ficha diz “{condicional.group()}”"
        if re.search(r"\bem caso de falha,[^.]*, enquanto\b", regra, re.IGNORECASE):
            return "A ficha dá um efeito diferente para cada tipo de alvo"
    return ""


def _teste_de_quem_reage(regra: str) -> bool:
    if re.search(r"\bconjurador (?:deve|realiza)\b", regra, re.IGNORECASE):
        return False
    return bool(re.search(r"\btestes? (?:de|contra)\b", regra, re.IGNORECASE)) and not (
        # "debuff em todos os testes de Fortitude" é penalidade, não um teste para resistir.
        re.search(r"\bem (?:todos os |seus )?testes de\b", regra, re.IGNORECASE)
    )


def sugestao_reacao(descricao: str) -> str:
    """Junta as regras que dizem como alguém resiste ao feitiço."""
    return " ".join(regra for regra in _regras(descricao) if _teste_de_quem_reage(regra))


def ler_mecanicas(descricao: str) -> tuple[dict[str, Any], list[str]]:
    """Devolve um perfil inicial e a lista do que foi encontrado na ficha."""
    regras = _regras(descricao)
    texto = "\n".join(regras)
    perfil: dict[str, Any] = {"tipos": [], "respostas": []}
    achados: list[str] = []

    dano: dict[str, str] = {}
    iniciais = re.findall(rf"({DADOS})\s+de dano(?:\s+(?:de\s+)?(?!(?:de|ao?|por|em|para|no|na)\b)([a-zà-ú]+))?", texto, re.IGNORECASE)
    # Fichas com uma tabela de danos dependem de uma escolha do mestre.
    if len(iniciais) == 1:
        dano["inicial"], dano["tipo_inicial"] = iniciais[0][0].replace(" ", ""), iniciais[0][1]
        achados.append(f"dano {dano['inicial']} {dano['tipo_inicial']}".strip())
    usos = ler_usos(descricao)
    if usos:
        perfil["usos"] = usos
        achados.append(f"{len(usos)} usos diferentes")
        if iniciais and not dano:
            perfil["tipos"].append("Dano")
    sustentado = re.search(
        r"(\+\d+(?:d\d+)?)\s+de dano\s+([a-zà-ú]+)\s+por\s+(turno|rodada)", texto, re.IGNORECASE
    )
    if sustentado:
        dano["sustentado"], dano["tipo_sustentado"], dano["frequencia"] = sustentado.groups()
        achados.append(f"dano contínuo {sustentado.group(1)} por {sustentado.group(3)}")
    if dano:
        perfil["dano"] = dano
        perfil["tipos"].append("Dano")

    cura = re.search(
        r"^((?:\d+d\d+|\d+)[^\n]*?\bmed(?:icina|\.)?\s+de\s+cura)", texto,
        re.IGNORECASE | re.MULTILINE,
    )
    if cura:
        perfil["cura"] = {"formula": cura.group(1).strip(), "recurso": "vida"}
        achados.append(f"cura {perfil['cura']['formula']}")
        continua = re.search(
            r"\+?(\d+(?:d\d+)?(?:\+\d+)?)\s+por\s+(?:rodada|turno)\s+durante\s+(\d+)",
            texto, re.IGNORECASE,
        )
        if continua:
            perfil["cura"]["continua"], perfil["cura"]["rodadas"] = continua.groups()
            achados.append(f"cura contínua {continua.group(1)} por {continua.group(2)} rodadas")
        perfil["tipos"].append("Cura")

    pv = re.search(r"^PV:\s*(\d+)", texto, re.IGNORECASE | re.MULTILINE)
    cobertura = next(
        (
            regra for regra in regras
            if re.match(r"(?:Protege contra|Defende|Impede a passagem|A barreira impede|O escudo pode)", regra)
        ),
        "",
    )
    if pv or cobertura:
        perfil["protecao"] = {"pv": pv.group(1) if pv else "", "cobertura": cobertura.rstrip(".")}
        # O PV também pode ser de um animal, um clone ou uma jaula.
        if cobertura or re.search(r"escudo|barreira|redoma|parede|muro|defesa|prote[gç]", descricao, re.IGNORECASE):
            perfil["tipos"].append("Proteção")
            achados.append(f"barreira com {pv.group(1)} PV" if pv else "proteção")
        else:
            achados.append(f"{pv.group(1)} PV")

    # A duração da cura contínua não é a do feitiço.
    texto_duracao = texto if not cura else ""
    quantidade = r"(\d+d\d+(?:\+\d+)?|\d+)\s+"
    # Com dois tempos escritos, como "4d6 horas ou 1d4+2 turnos", vale o do combate.
    duracao = re.search(
        rf"(?:Durante|Duração de|Duração:|por|pelos próximos|\bou)\s+{quantidade}(turno|rodada)s?\b",
        texto_duracao, re.IGNORECASE,
    ) or re.search(
        rf"(?:Durante|Duração de|Duração:|por|pelos próximos)\s+{quantidade}(minuto|hora|dia)s?\b",
        texto_duracao, re.IGNORECASE,
    )
    if duracao:
        perfil["duracao"] = {
            "valor": duracao.group(1), "unidade": UNIDADES[duracao.group(2).casefold()],
        }
        achados.append(f"duração de {duracao.group(1)} {duracao.group(2)}(s)")
    elif re.search(r"\b(?:no|pelo) próximo turno\b", texto_duracao, re.IGNORECASE):
        perfil["duracao"] = {"valor": "1", "unidade": "Turno"}
        achados.append("duração de 1 turno")
    elif re.search(r"\bDurante uma cena\b", texto, re.IGNORECASE):
        perfil["duracao"] = {"unidade": "Cena"}
        achados.append("duração de uma cena")

    reacao = sugestao_reacao(descricao)
    if reacao:
        for pericia in ("Vontade", "Fortitude", "Reflexo", "Percepção"):
            if re.search(rf"\b{pericia}\b", reacao, re.IGNORECASE):
                perfil["respostas"].append(pericia)
                achados.append(f"teste de {pericia}")
        if perfil["respostas"]:
            perfil["detalhes_resposta"] = reacao[:300]
        if "Percepção" in perfil["respostas"]:
            perfil["quem_reage"] = "Quem observa o alvo"
        elif perfil["respostas"]:
            perfil["quem_reage"] = "O alvo"

    condicao, regra_efeito = "", ""
    for regra in regras:
        # "Protege contra paralisia" descreve a defesa, não uma condição causada.
        if cobertura or re.match(r"Medibrux", regra, re.IGNORECASE):
            break
        encontrada = next(
            (nome for trecho, nome in CONDICOES if trecho in regra.casefold()), ""
        )
        condicao = condicao or encontrada
        if not regra_efeito and PENALIDADE.search(regra):
            regra_efeito = regra
    if not condicao and re.search(r"\bvítima incapaz de agir\b", descricao, re.IGNORECASE):
        condicao = "Incapaz de agir"
    if condicao or regra_efeito:
        perfil["efeito_combate"] = {"condicao": condicao, "regra": regra_efeito.rstrip(".")[:300]}
        perfil["tipos"].append("Controle" if condicao else "Debuff")
        achados.append(f"efeito: {condicao or 'penalidade'}")

    if re.search(r"\btodos os alvos (?:atingidos|alcançados)\b", texto, re.IGNORECASE):
        perfil["alvo"] = "Múltiplos"
        achados.append("atinge vários alvos")

    contras = [
        nome.strip()
        for lista in re.findall(r"^Contra-feitiço:\s*(.+?)\.?$", texto, re.IGNORECASE | re.MULTILINE)
        for nome in re.split(r",| ou ", lista)
    ]
    if re.search(r"\bFinite (?:In|En)cantatem\b", texto, re.IGNORECASE):
        # O arquivo do feitiço usa esta grafia; as descrições usam também "Incantatem".
        contras.append("Finite Encantatem")
    if contras:
        perfil["contramagia"] = contras
        achados.append(f"contra-feitiço: {', '.join(contras)}")

    ajuste = re.search(
        r"(?:conjurad|usad)[oa] como reação[^\n]*?\+(\d+)", texto, re.IGNORECASE
    )
    if ajuste or "Reação" in regras:
        perfil["defesa"] = {
            "momento": "Ambas" if ajuste else "Reação",
            "ajuste_cd_reacao": int(ajuste.group(1)) if ajuste else 0,
        }
        if not ajuste:
            perfil["tipo_acao"] = "Reação"
        achados.append(
            f"pode ser reação (CD +{ajuste.group(1)})" if ajuste else "usado como reação"
        )
    return normalizar_perfil(perfil), achados


def sugerir_opcoes(descricao: str) -> dict[str, dict[str, str]]:
    """Liga cada menu da revisão às opções que a ficha indica, com o motivo de cada uma."""
    perfil, _ = ler_mecanicas(descricao)
    sugestoes: dict[str, dict[str, str]] = {}

    def sugerir(menu: str, opcao: str, motivo: str) -> None:
        sugestoes.setdefault(menu, {})[opcao] = motivo

    lampejo = re.search(
        r"\b(?:conjura|lança|dispara|emite)(?:ndo)? um lampejo\b|\bo lampejo, ao atingir\b",
        descricao, re.IGNORECASE,
    )
    if lampejo:
        sugerir("mira", "Lampejo", "A ficha descreve um lampejo")
        sugerir("respostas", "Esquiva", "Lampejos podem ser esquivados")

    sustentada = re.search(
        r"\benquanto (?:for |o \w+ )?sustent|\bsustentação (?:constante|contínua)\b"
        r"|\bsustentad[oa] de forma constante\b|\bpor (?:turno|rodada) sustentad"
        r"|\bmanter (?:a )?concentração\b|\bperde a concentração\b",
        descricao, re.IGNORECASE,
    )
    if sustentada:
        sugerir("ativacao", "Sustentada", "A ficha fala em sustentar o feitiço")

    if perfil["alvo"]:
        sugerir("alvo", perfil["alvo"], "A ficha fala em todos os alvos atingidos")

    motivos_tipos = {
        "Dano": "A ficha tem uma fórmula de dano",
        "Cura": "A ficha tem uma fórmula de cura",
        "Proteção": "A ficha descreve uma proteção",
        "Debuff": "A ficha descreve uma penalidade",
        "Controle": "A ficha descreve uma condição no alvo",
    }
    for tipo in perfil["tipos"]:
        sugerir("tipos", tipo, motivos_tipos[tipo])

    pericias = [item for item in perfil["respostas"] if item != "Contra-feitiço"]
    for pericia in pericias:
        sugerir("respostas", pericia, f"A ficha pede teste de {pericia}")
    if pericias:
        observa = perfil["quem_reage"] == "Quem observa o alvo"
        sugerir(
            "quem_reage", perfil["quem_reage"],
            "O teste é de quem percebe o alvo" if observa else "A ficha pede um teste para resistir",
        )

    duracao = perfil["duracao"]
    unidade = duracao["unidade"]
    if unidade:
        quantidade = f"{duracao['valor']} {unidade.casefold()}(s)" if duracao["valor"] else "uma cena"
        sugerir("unidade", unidade, f"A ficha diz: {quantidade}")
    if perfil["protecao"]["pv"]:
        sugerir("encerramento", "Proteção com PV", f"A barreira tem {perfil['protecao']['pv']} PV")
    elif sustentada:
        sugerir("encerramento", "Sustentado", "A ficha fala em sustentar o feitiço")
    elif unidade == "Cena":
        sugerir("encerramento", "Até o fim da cena", "A ficha diz: uma cena")
    elif unidade:
        sugerir("encerramento", "Duração definida", "A ficha diz quanto tempo dura")
    elif (
        perfil["tipos"]
        and set(perfil["tipos"]) <= {"Dano", "Cura"}
        and not perfil["dano"]["sustentado"]
        and not perfil["cura"]["continua"]
    ):
        motivo = "A ficha não fala em efeito que continua"
        sugerir("unidade", "Instantâneo", motivo)
        sugerir("encerramento", "Uso único (instantâneo)", motivo)

    varios = indicio_de_varios_usos(descricao)
    if varios:
        sugerir("usos", "Mais de um uso", varios)

    momento = perfil["defesa"]["momento"]
    if momento != "Não é defesa":
        sugerir("momento", momento, "A ficha diz que pode ser reação")
        if momento == "Reação":
            sugerir("tipo_acao", "Reação", "A ficha diz que é uma reação")
    return sugestoes
