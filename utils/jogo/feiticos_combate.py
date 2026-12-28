from __future__ import annotations

import json
import os
import re
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any


INICIO_BLOCO = "<!-- GRIMORY_COMBATE"
FIM_BLOCO = "GRIMORY_COMBATE -->"
PADRAO_BLOCO = re.compile(
    rf"\n?{re.escape(INICIO_BLOCO)}\s*\n(?P<json>.*?)\n{re.escape(FIM_BLOCO)}\n?",
    re.DOTALL,
)

MIRAS = ("Lampejo", "Campo de Visão", "Intuição", "Contato", "Pessoal", "Especial")
ALCANCES = ("Pessoal", "Contato", "Curto", "Médio", "Longo", "Campo de Visão", "Especial")
ALVOS = ("Indivíduo", "Criatura", "Objeto", "Ponto", "Múltiplos", "Área", "Nenhum", "Especial")
TIPOS_ACAO = ("Livre", "Movimento", "Padrão", "Completa", "Reação")
ATIVACOES = ("Instantânea", "Sustentada", "Preparada")
UNIDADES_DURACAO = ("Instantâneo", "Turno", "Rodada", "Minuto", "Hora", "Dia", "Cena", "Especial")
TIPOS_EFEITO = (
    "Dano",
    "Cura",
    "Proteção",
    "Buff",
    "Debuff",
    "Controle",
    "Invocação",
    "Transformação",
    "Utilidade",
)
MOMENTOS_DEFESA = ("Não é defesa", "Antecipada", "Reação", "Ambas")
RESPOSTAS = (
    "Nenhuma",
    "Esquiva",
    "Defesa",
    "Contra-feitiço",
    "Vontade",
    "Fortitude",
    "Reflexo",
    "Percepção",
    "Especial",
)
QUEM_REAGE = (
    "O alvo",
    "Quem está na área",
    "Quem observa o alvo",
    "Quem interage com o alvo",
    "Ninguém",
    "Outro",
)
# Tipos que deixam uma condição no alvo, como paralisia ou bônus.
TIPOS_COM_EFEITO = {"Buff", "Debuff", "Controle"}
# Perguntas em que "nenhum" é uma resposta válida, com o nome mostrado se faltar
# responder. As respondidas assim ficam em ``conferidos`` no perfil.
PERGUNTAS_COM_NENHUM = {
    "respostas": "resposta do alvo",
    "usos": "se tem mais de um uso",
    "efeito": "efeito no combate",
    "momento": "uso como defesa",
    "alvos": "feitiços que este anula",
    "propria": "feitiços que anulam este",
    "defesas": "defesas que bloqueiam este",
}
# Campo da ficha publicada que reúne as regras gerais do feitiço.
TITULO_PROPRIEDADES = "Propriedades Mágicas:"
LIMITE_VALOR_CAMPO = 1024
ACUMULOS = ("Não acumula", "Acumula", "Substitui o anterior", "Especial")


def perfil_vazio() -> dict[str, Any]:
    return {
        "versao": 2,
        "estado": "rascunho",
        "mira": "",
        "detalhes_mira": "",
        "tipo_acao": "",
        "ativacao": "",
        "gatilho": "",
        "duracao": {"valor": "", "unidade": "", "especial": "", "fora_combate": "", "em_combate": ""},
        "alcance": "",
        "detalhes_alcance": "",
        "alvo": "",
        "detalhes_alvo": "",
        "area": "",
        "tipos": [],
        "quem_reage": "",
        "detalhes_quem_reage": "",
        "respostas": [],
        "detalhes_resposta": "",
        "acumulo": "",
        "detalhes_acumulo": "",
        "encerramento": "",
        "encerramento_tipo": "",
        "contramagia": [],
        "concentracao": {
            "exigida": False,
            "pericia": "Vontade",
            "cd": "Mesma CD do feitiço",
            "gatilho": "Sempre que houver uma distração",
        },
        "protecao": {"pv": "", "cobertura": "", "reducao": ""},
        "dano": {
            "inicial": "",
            "tipo_inicial": "",
            "sustentado": "",
            "tipo_sustentado": "",
            "frequencia": "",
        },
        "cura": {"formula": "", "recurso": "", "frequencia": "", "continua": "", "rodadas": ""},
        "efeito_combate": {"condicao": "", "regra": ""},
        "usos": [],
        "defesa": {
            "momento": "Não é defesa",
            "ajuste_cd_reacao": 0,
            "ocasioes": "",
            "propriedades": [],
        },
        "contra_feitico": {
            "feiticos": [],
        },
        # Defesas que seguram este feitiço sem encerrá-lo, ao contrário da contramagia.
        "bloqueio": [],
        # Chaves de PERGUNTAS_COM_NENHUM que quem revisa já respondeu.
        "conferidos": [],
        "resposta_contrafeitico_automatica": False,
    }


def _nomes_sem_repetir(valor: Any) -> list[str]:
    if isinstance(valor, str):
        valor = [valor]
    elif not isinstance(valor, (list, tuple, set)):
        valor = []
    return list(dict.fromkeys(str(nome).strip() for nome in valor if str(nome).strip()))


def normalizar_perfil(dados: dict[str, Any] | None) -> dict[str, Any]:
    perfil = perfil_vazio()
    if not dados:
        return perfil
    for chave, valor in dados.items():
        if chave in perfil and isinstance(perfil[chave], dict) and isinstance(valor, dict):
            perfil[chave].update(deepcopy(valor))
        else:
            perfil[chave] = deepcopy(valor)
    perfil["versao"] = 2
    duracao = perfil.get("duracao", {})
    if isinstance(duracao, dict):
        unidade = str(duracao.get("unidade", "")).strip()
        duracao["unidade"] = {"Minutos": "Minuto", "Horas": "Hora", "Dias": "Dia"}.get(unidade, unidade)
    # Descrições narrativas de efeitos duplicam a descrição principal do feitiço.
    perfil.pop("efeitos", None)
    tipos = perfil.get("tipos", [])
    if isinstance(tipos, str):
        tipos = [tipos]
    elif not isinstance(tipos, (list, tuple, set)):
        tipos = []
    perfil["tipos"] = [tipo for tipo in tipos if tipo != "Contra-feitiço"]
    usos = perfil.get("usos")
    perfil["usos"] = [
        {campo: str(uso.get(campo, "")).strip() for campo in ("nome", "cd", "texto")}
        for uso in (usos if isinstance(usos, list) else [])
        if isinstance(uso, dict) and uso.get("nome") and uso.get("texto")
    ]
    contramagias = perfil.get("contramagia", [])
    if isinstance(contramagias, str):
        contramagias = [contramagias] if contramagias.strip() else []
    elif not isinstance(contramagias, (list, tuple, set)):
        contramagias = []
    perfil["contramagia"] = list(dict.fromkeys(
        str(nome).strip() for nome in contramagias if str(nome).strip()
    ))
    contra = perfil.get("contra_feitico", {})
    if not isinstance(contra, dict):
        contra = {}
    feiticos = contra.get("feiticos", [])
    if isinstance(feiticos, str):
        feiticos = [feiticos] if feiticos.strip() else []
    elif not isinstance(feiticos, (list, tuple, set)):
        feiticos = []
    perfil["contra_feitico"] = {
        "feiticos": list(dict.fromkeys(
            str(nome).strip() for nome in feiticos if str(nome).strip()
        ))
    }
    perfil["bloqueio"] = _nomes_sem_repetir(perfil.get("bloqueio"))
    # Uma lista preenchida responde a pergunta; se ela esvaziar, a pergunta volta.
    preenchidos = {
        "usos": perfil["usos"],
        "alvos": perfil["contra_feitico"]["feiticos"],
        "propria": perfil["contramagia"],
        "defesas": perfil["bloqueio"],
    }
    perfil["conferidos"] = [
        chave for chave in _nomes_sem_repetir(perfil.get("conferidos"))
        if chave in PERGUNTAS_COM_NENHUM and not preenchidos.get(chave)
    ]

    mira = str(perfil.get("mira", "")).strip()
    if mira and mira not in MIRAS:
        if not perfil.get("detalhes_mira"):
            perfil["detalhes_mira"] = mira
        perfil["mira"] = "Especial"

    alcance = str(perfil.get("alcance", "")).strip()
    if alcance and alcance not in ALCANCES:
        if not perfil.get("detalhes_alcance"):
            perfil["detalhes_alcance"] = alcance
        perfil["alcance"] = "Especial"

    if perfil.get("alvo") == "Pessoal":
        # Nome antigo da opção; as fichas já revisadas continuam valendo.
        perfil["alvo"] = "Indivíduo"
    alvo = str(perfil.get("alvo", "")).strip()
    area = str(perfil.get("area", "")).strip()
    if area and not alvo:
        perfil["alvo"] = "Área"
    elif alvo and alvo not in ALVOS:
        if not perfil.get("detalhes_alvo"):
            perfil["detalhes_alvo"] = alvo
        perfil["alvo"] = "Especial"
    ativacao = perfil.get("ativacao")
    sustentada = ativacao == "Sustentada"
    perfil["concentracao"].update(
        {
            "exigida": sustentada,
            "pericia": "Vontade",
            "cd": "Mesma CD do feitiço",
            "gatilho": "Sempre que houver uma distração",
        }
    )
    # Esquiva e Reflexo permanecem escolhas do mestre. Um contra-feitiço
    # catalogado, porém, também habilita automaticamente essa resposta.
    respostas = [item for item in perfil.get("respostas", []) if item in RESPOSTAS]
    resposta_auto = bool(perfil.get("resposta_contrafeitico_automatica"))
    if perfil.get("contramagia") and "Contra-feitiço" not in respostas:
        respostas.append("Contra-feitiço")
        resposta_auto = True
    elif not perfil.get("contramagia") and resposta_auto:
        respostas = [item for item in respostas if item != "Contra-feitiço"]
        resposta_auto = False
    perfil["resposta_contrafeitico_automatica"] = resposta_auto
    if len(respostas) > 1:
        respostas = [item for item in respostas if item != "Nenhuma"]
    perfil["respostas"] = respostas
    return perfil


def extrair_perfil(conteudo: str) -> dict[str, Any] | None:
    encontrado = PADRAO_BLOCO.search(conteudo)
    if encontrado is None:
        return None
    dados = json.loads(encontrado.group("json"))
    if not isinstance(dados, dict):
        raise ValueError("O bloco técnico de combate precisa conter um objeto JSON.")
    return normalizar_perfil(dados)


def remover_bloco(conteudo: str) -> str:
    return PADRAO_BLOCO.sub("\n", conteudo, count=1).strip() + "\n"


def aplicar_perfil(conteudo: str, perfil: dict[str, Any]) -> str:
    base = remover_bloco(conteudo).rstrip()
    bloco = (
        f"{INICIO_BLOCO}\n"
        f"{json.dumps(normalizar_perfil(perfil), ensure_ascii=False, indent=2)}\n"
        f"{FIM_BLOCO}"
    )
    linhas = base.splitlines()
    indice_titulo = next(
        (indice for indice, linha in enumerate(linhas) if linha.startswith("# ")),
        None,
    )
    if indice_titulo is None:
        return f"{bloco}\n\n{base}\n"
    linhas[indice_titulo + 1:indice_titulo + 1] = ["", bloco]
    return "\n".join(linhas).rstrip() + "\n"


def escrever_atomico(caminho: Path, conteudo: str) -> None:
    caminho = caminho.resolve()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    descritor, temporario = tempfile.mkstemp(
        prefix=f".{caminho.name}.", suffix=".tmp", dir=caminho.parent
    )
    os.close(descritor)
    temporario_path = Path(temporario)
    try:
        temporario_path.write_text(conteudo, encoding="utf-8", newline="\n")
        os.replace(temporario_path, caminho)
    finally:
        temporario_path.unlink(missing_ok=True)


def salvar_perfil(caminho: Path, perfil: dict[str, Any]) -> None:
    conteudo = caminho.read_text(encoding="utf-8")
    escrever_atomico(caminho, aplicar_perfil(conteudo, perfil))


PADRAO_MECANICA_LEGADA = re.compile(
    r"^\*\*(?:"
    r"(?:PV\s*:.*)|"
    r"(?:Rea[cç][aã]o)|"
    r"(?:Instant[aâ]neo)|"
    r"(?:Dura[cç][aã]o\b.*)|"
    # Só a linha que já começa pelo valor; frases escritas pelo mestre ficam.
    r"(?:\+?\d*d\d+(?:\s*[+\-]\s*[^ ]+)?\s+de\s+(?:dano|cura).*)|"
    r"(?:\+?\d+(?:d\d+)?\s[^:]*\bdano\b.*por\s+(?:turno|rodada).*)|"
    r"(?:\d+(?:d\d+)?\s*\+.*\bmed(?:icina|\.)?\s+de\s+cura\b.*)"
    r")\.?\*\*$",
    re.IGNORECASE,
)


def limpar_mecanicas_legadas(descricao: str) -> str:
    linhas = [
        linha
        for linha in descricao.splitlines()
        # Uma linha que também explica um teste perderia a regra se fosse retirada.
        if not PADRAO_MECANICA_LEGADA.match(linha.strip())
        or re.search(r"\bteste\b", linha, re.IGNORECASE)
    ]
    return "\n".join(linhas).strip()


def substituir_descricao(conteudo: str, descricao: str) -> str:
    linhas = conteudo.splitlines()
    inicio = next(
        (
            indice
            for indice, linha in enumerate(linhas)
            if linha.strip().casefold() in {"descrição:", "descricao:"}
        ),
        None,
    )
    if inicio is None:
        raise ValueError("A ficha não possui o campo Descrição.")
    fim = len(linhas)
    for indice in range(inicio + 1, len(linhas)):
        linha = linhas[indice].strip()
        if linha.endswith(":") and not linha.startswith(("**", "`", "_")):
            fim = indice
            break
    novas = linhas[: inicio + 1] + descricao.strip().splitlines() + [""] + linhas[fim:]
    return "\n".join(novas).rstrip() + "\n"


def salvar_revisao(caminho: Path, perfil: dict[str, Any], descricao: str) -> None:
    conteudo = caminho.read_text(encoding="utf-8")
    conteudo = remover_bloco(conteudo)
    conteudo = substituir_descricao(conteudo, descricao)
    escrever_atomico(caminho, aplicar_perfil(conteudo, perfil))


def _plural(valor: str, unidade: str) -> str:
    if unidade in {"Minuto", "Hora", "Dia"}:
        return {"Minuto": "minuto(s)", "Hora": "hora(s)", "Dia": "dia(s)"}[unidade]
    if not valor or valor == "1":
        return unidade.casefold()
    mapa = {
        "Turno": "turnos",
        "Rodada": "rodadas",
        "Cena": "cenas",
    }
    return mapa.get(unidade, unidade.casefold())


def linha_duracao(perfil: dict[str, Any]) -> str:
    ativacao = perfil.get("ativacao", "")
    duracao = perfil.get("duracao", {})
    unidade = str(duracao.get("unidade", ""))
    valor = str(duracao.get("valor", "")).strip()
    if unidade == "Especial":
        fora = str(duracao.get("fora_combate", "")).strip()
        dentro = str(duracao.get("em_combate", "")).strip()
        especial = str(duracao.get("especial", "")).strip()
        partes = []
        if fora and dentro:
            partes.extend((f"Fora de combate: {fora}", f"Em combate: {dentro}"))
        elif especial:
            partes.append(especial)
        return f"Duração: {'; '.join(partes)}." if partes else ""
    if unidade == "Instantâneo" or (not unidade and ativacao == "Instantânea"):
        return "Duração: Instantânea."
    if unidade == "Cena":
        if not valor:
            return "Duração: Cena."
        return f"Duração: {valor} {_plural(valor, unidade)}."
    if unidade:
        if not valor:
            return ""
        quantidade = valor
        return f"Duração: {quantidade} {_plural(quantidade, unidade)}."
    return ""


def texto_simples(texto: str) -> str:
    return " ".join(re.sub(r"[*_`]", "", texto).split()).casefold().rstrip(".")


def separar_regras(descricao: str) -> tuple[str, list[str]]:
    """Separa a narração das frases de regra, que nas fichas ficam em negrito.

    O subtítulo do topo, como "Medibruxaria", volta em negrito com itálico.
    """
    narracao: list[str] = []
    regras: list[str] = []
    linhas = [linha.strip() for linha in descricao.strip().splitlines()]
    for indice, texto in enumerate(linhas):
        negrito = re.fullmatch(r"\*\*(.+)\*\*", texto)
        frase = texto.rstrip("*_").endswith(".")
        subtitulo = re.fullmatch(r"([*_]+)([^*_]+)\1", texto)
        if subtitulo and not frase and not any(narracao):
            narracao.append(f"***{subtitulo.group(2).strip()}***")
            continue
        titulo_no_meio = not frase and any(
            linha and not linha.startswith("**") for linha in linhas[indice + 1:]
        )
        if negrito is None or titulo_no_meio:
            narracao.append(texto)
        else:
            regras.append(re.sub(r"\*\*|__|`", "", negrito.group(1)).strip())
    return "\n".join(narracao).strip(), regras


def _sem_pontuacao(texto: str) -> str:
    """Deixa "Seres vivos: recebem" igual a "Seres vivos recebem" na comparação."""
    return " ".join(re.sub(r"[:;,.]+(?=\s|$)", " ", texto_simples(texto)).split())


def _linha_do_uso(uso: dict[str, str]) -> str:
    """Escreve o uso com o nome na frente, para separar "Objetos" de "Seres vivos"."""
    nome, cd = uso["nome"].strip().rstrip(".:… "), uso["cd"]
    mudanca = f"{cd} CD" if cd.startswith(("+", "-")) else f"CD {cd}" if cd else ""
    texto = f"{uso['texto'].rstrip('.')}."
    # Nas fichas lidas sozinhas, o nome já é o começo da frase.
    if _sem_pontuacao(texto).startswith(_sem_pontuacao(nome)):
        return f"{mudanca}: {texto}" if mudanca else texto
    return f"{nome} ({mudanca}): {texto}" if mudanca else f"{nome}: {texto}"


def _repete_uso(frase: str, usos: list[dict[str, str]]) -> bool:
    """Diz se a frase é a de um uso, com no máximo três palavras a mais."""
    frase = _sem_pontuacao(frase)
    for uso in usos:
        texto = _sem_pontuacao(uso["texto"])
        if len(texto.split()) > 3 and texto in frase:
            return len(frase.split()) - len(texto.split()) <= 3
    return False


def linhas_do_feitico(
    perfil_original: dict[str, Any] | None,
    regras: list[str] | tuple[str, ...] = (),
    descricao: str = "",
) -> list[str]:
    """O que este feitiço faz: as frases do mestre, cura, PV de barreira e dano.

    O que uma frase de ``regras`` já diz não é repetido em forma de campo.
    """
    perfil = normalizar_perfil(perfil_original)
    linhas = list(regras)

    def ja_escrito(trecho: str) -> bool:
        return any(_sem_pontuacao(trecho) in _sem_pontuacao(linha) for linha in linhas)

    for uso in perfil["usos"]:
        if _sem_pontuacao(uso["texto"]) in _sem_pontuacao(descricao) or ja_escrito(uso["texto"]):
            continue
        linhas.append(_linha_do_uso(uso))

    # A condição ("Cego") só serve ao combate; na ficha vale a frase escrita.
    for frase in (
        perfil.get("efeito_combate", {}).get("regra", ""),
        perfil.get("detalhes_resposta", ""),
    ):
        frase = " ".join(str(frase).split()).rstrip(".")
        if frase and not ja_escrito(frase) and not _repete_uso(frase, perfil["usos"]):
            linhas.append(f"{frase}.")
    cura = perfil.get("cura", {})
    if cura.get("formula"):
        formula = str(cura["formula"]).strip().rstrip(".")
        recurso = str(cura.get("recurso", "vida")).strip() or "vida"
        frequencia = str(cura.get("frequencia", "")).strip()
        continua = str(cura.get("continua", "")).strip()
        texto = formula
        if recurso != "vida" or not re.search(r"\bcura\b", formula, re.IGNORECASE):
            texto += f" de recuperação de {recurso}"
        if frequencia:
            texto += f" por {frequencia}"
        if continua:
            if continua.isdigit():
                continua = f"+{continua}"
            texto += f" instantaneamente e {continua} por rodada"
            rodadas = str(cura.get("rodadas", "")).strip()
            if rodadas:
                texto += f" durante {rodadas} {'rodada' if rodadas == '1' else 'rodadas'}"
        if not ja_escrito(texto):
            linhas.append(f"{texto}.")
    protecao = perfil.get("protecao", {})
    if protecao.get("pv"):
        linhas.append(f"PV: {str(protecao['pv']).rstrip('.')}.")
    cobertura = str(protecao.get("cobertura", "")).strip().rstrip(".")
    if cobertura and not ja_escrito(cobertura):
        linhas.append(f"Cobertura: {cobertura}.")
    dano = perfil.get("dano", {})
    danos: list[str] = []
    if dano.get("inicial") and not ja_escrito(f"{dano['inicial']} de dano"):
        tipo = f" {dano.get('tipo_inicial', '').strip()}" if dano.get("tipo_inicial") else ""
        danos.append(f"{dano['inicial']} de dano{tipo}")
    if dano.get("sustentado") and not ja_escrito(f"{dano['sustentado']} de dano"):
        tipo = f" {dano.get('tipo_sustentado', '').strip()}" if dano.get("tipo_sustentado") else ""
        frequencia = str(dano.get("frequencia", "turno")).strip() or "turno"
        danos.append(f"{dano['sustentado']} de dano{tipo} por {frequencia} sustentado")
    if danos:
        linhas.append(", ".join(danos) + ".")
    return linhas


def linhas_gerais(
    perfil_original: dict[str, Any] | None,
    nome_feitico: str = "",
) -> list[str]:
    """Regras que todo feitiço tem: tipo, alcance, alvo, duração e contra-feitiços."""
    perfil = normalizar_perfil(perfil_original)
    linhas: list[str] = []
    if perfil.get("mira"):
        mira = str(perfil["mira"])
        detalhes = str(perfil.get("detalhes_mira", "")).strip().rstrip(".")
        linhas.append(
            f"Tipo de Feitiço: {mira} — {detalhes}."
            if detalhes
            else f"Tipo de Feitiço: {mira}."
        )
    if perfil.get("alcance"):
        alcance = str(perfil["alcance"])
        detalhes = str(perfil.get("detalhes_alcance", "")).strip().rstrip(".")
        linhas.append(
            f"Alcance: {alcance} — {detalhes}."
            if detalhes
            else f"Alcance: {alcance}."
        )
    if perfil.get("alvo"):
        alvo = str(perfil["alvo"])
        detalhes = (
            str(perfil.get("area", "")).strip().rstrip(".")
            if alvo == "Área"
            else str(perfil.get("detalhes_alvo", "")).strip().rstrip(".")
        )
        linhas.append(
            f"Alvo: {alvo} — {detalhes}." if detalhes else f"Alvo: {alvo}."
        )
    ativacao = str(perfil.get("ativacao", "")).strip()
    if ativacao:
        linhas.append(f"Tempo de Execução: {ativacao}.")
    duracao = linha_duracao(perfil)
    # A duração é uma regra própria e aparece mesmo quando a execução é instantânea.
    if duracao:
        linhas.append(duracao)
    if nome_feitico:
        anulados = perfil.get("contra_feitico", {}).get("feiticos", [])
        contramagias = perfil.get("contramagia", [])
        linhas.append(
            f"Feitiços anulados por {nome_feitico}: "
            f"{', '.join(anulados) if anulados else 'Nenhum (não é contra-feitiço).'}"
        )
        linhas.append(
            f"Contra-feitiço de {nome_feitico}: "
            f"{', '.join(contramagias) if contramagias else 'Nenhum.'}"
        )
        if perfil["bloqueio"]:
            linhas.append(f"Defesas contra {nome_feitico}: {', '.join(perfil['bloqueio'])}")
    return linhas


def descricao_publica(descricao: str, perfil: dict[str, Any] | None) -> str:
    """Junta a narração e o que o feitiço faz, que aparece em negrito."""
    narracao, regras = separar_regras(descricao)
    partes = [narracao] if narracao else []
    partes.extend(f"**{linha}**" for linha in linhas_do_feitico(perfil, regras, descricao))
    return "\n".join(partes)


def propriedades_magicas(
    perfil: dict[str, Any] | None,
    nome_feitico: str = "",
) -> list[str]:
    """Texto do campo "Propriedades Mágicas", dividido se passar do limite do Discord."""
    valores: list[str] = []
    for linha in linhas_gerais(perfil, nome_feitico):
        if len(linha) > LIMITE_VALOR_CAMPO - 2:
            linha = f"{linha[:LIMITE_VALOR_CAMPO - 3]}…"
        texto = f"`{linha}`"
        if valores and len(valores[-1]) + len(texto) + 1 <= LIMITE_VALOR_CAMPO:
            valores[-1] += f"\n{texto}"
        else:
            valores.append(texto)
    return valores


def encerramento_proprio(perfil: dict[str, Any]) -> bool:
    """Indica se o encerramento foi escrito à mão, e não escolhido pronto."""
    return bool(perfil.get("encerramento")) and perfil.get("encerramento_tipo") in {
        "", None, "Condição específica",
    }


def alvo_reage(perfil: dict[str, Any]) -> bool:
    """Indica se cabe ao próprio alvo fazer o teste de resistência."""
    return (perfil.get("quem_reage") or "O alvo") in {"O alvo", "Quem está na área"}


def perguntas_sem_resposta(perfil_original: dict[str, Any] | None) -> list[str]:
    """Perguntas em que ainda falta escolher algo ou dizer que não há nada."""
    perfil = normalizar_perfil(perfil_original)
    efeito = perfil["efeito_combate"]
    respostas = perfil["respostas"]
    if perfil["resposta_contrafeitico_automatica"]:
        # O contra-feitiço entrou sozinho; ninguém disse ainda se há um teste.
        respostas = [item for item in respostas if item != "Contra-feitiço"]
    respondidas = {
        "respostas": respostas,
        "usos": perfil["usos"],
        "efeito": (
            perfil["usos"]
            or efeito.get("condicao")
            or efeito.get("regra")
            or not TIPOS_COM_EFEITO & set(perfil["tipos"])
        ),
        "momento": perfil["defesa"].get("momento") not in {"", None, "Não é defesa"},
        "alvos": perfil["contra_feitico"]["feiticos"],
        "propria": perfil["contramagia"],
        "defesas": perfil["bloqueio"],
    }
    return [
        chave for chave in PERGUNTAS_COM_NENHUM
        if not respondidas[chave] and chave not in perfil["conferidos"]
    ]


def pendencias(perfil_original: dict[str, Any] | None) -> list[str]:
    perfil = normalizar_perfil(perfil_original)
    faltas = []
    for chave, rotulo in (
        ("mira", "forma de mira"),
        ("alcance", "alcance"),
        ("alvo", "tipo de alvo"),
        ("tipo_acao", "tipo de ação"),
        ("ativacao", "ativação"),
        ("tipos", "tipo de efeito"),
        ("quem_reage", "quem reage"),
        ("acumulo", "acúmulo"),
        ("encerramento", "interrupção ou encerramento"),
    ):
        if not perfil.get(chave):
            faltas.append(rotulo)
    faltas.extend(PERGUNTAS_COM_NENHUM[chave] for chave in perguntas_sem_resposta(perfil))
    if perfil.get("mira") == "Especial" and not perfil.get("detalhes_mira"):
        faltas.append("condição especial da manifestação")
    if perfil.get("alcance") == "Especial" and not perfil.get("detalhes_alcance"):
        faltas.append("condição especial do alcance")
    if perfil.get("alvo") == "Especial" and not perfil.get("detalhes_alvo"):
        faltas.append("condição especial do alvo")
    if perfil.get("alvo") == "Área" and not perfil.get("area"):
        faltas.append("dimensões e afetados da área")
    if perfil.get("quem_reage") == "Outro" and not perfil.get("detalhes_quem_reage"):
        faltas.append("quem reage ao feitiço")
    # A regra especial pode já estar escrita na condição de encerramento.
    if (
        "Especial" in perfil.get("respostas", [])
        and not perfil.get("detalhes_resposta")
        and not encerramento_proprio(perfil)
    ):
        faltas.append("descrição da resposta especial")
    if perfil.get("acumulo") == "Especial" and not perfil.get("detalhes_acumulo"):
        faltas.append("descrição do acúmulo especial")
    if perfil.get("ativacao") == "Preparada" and not perfil.get("gatilho"):
        faltas.append("gatilho da magia preparada")
    duracao = perfil.get("duracao", {})
    unidade_duracao = str(duracao.get("unidade", ""))
    duracao_definida = perfil.get("encerramento_tipo") == "Duração definida"
    if not unidade_duracao and (perfil.get("ativacao") != "Instantânea" or duracao_definida):
        faltas.append("duração")
    if unidade_duracao in {"Turno", "Rodada", "Minuto", "Hora", "Dia"} and not str(duracao.get("valor", "")).strip():
        faltas.append("quantidade da duração")
    if unidade_duracao == "Especial":
        fora = str(duracao.get("fora_combate", "")).strip()
        dentro = str(duracao.get("em_combate", "")).strip()
        if not str(duracao.get("especial", "")).strip() and not (fora and dentro):
            faltas.append("duração especial ou duração dentro e fora de combate")
        elif bool(fora) != bool(dentro):
            faltas.append("duração para combate e fora de combate")
    # Com usos cadastrados, os valores ficam na frase de cada uso.
    sem_usos = not perfil["usos"]
    if sem_usos and "Dano" in perfil.get("tipos", []) and not perfil.get("dano", {}).get("inicial") and not perfil.get("dano", {}).get("sustentado"):
        faltas.append("dano")
    if sem_usos and "Cura" in perfil.get("tipos", []) and not perfil.get("cura", {}).get("formula"):
        faltas.append("cura")
    if sem_usos and "Proteção" in perfil.get("tipos", []) and not any(perfil.get("protecao", {}).values()):
        faltas.append("proteção")
    defesa = perfil.get("defesa", {})
    if defesa.get("momento") in {"Antecipada", "Reação", "Ambas"} and not (
        defesa.get("propriedades") or defesa.get("ocasioes")
    ):
        faltas.append("ocasiões da defesa")
    return faltas
