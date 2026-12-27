from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


RAIZ_PROJETO = Path(__file__).resolve().parents[2]
PASTA_BIBLIOTECA = RAIZ_PROJETO / "biblioteca"
ARQUIVO_ESTADO = RAIZ_PROJETO / "arquivo" / "ultimo-backup.json"

# Horário de Brasília fixo: não depende do relógio nem do sistema da hospedagem.
FUSO_BRASILIA = timezone(timedelta(hours=-3))
HORA_BACKUP = 4

# As imagens passam do limite de anexo do Discord e quase não mudam.
EXTENSOES_DADOS = {".md", ".json", ".txt"}
SISTEMA_UNIX = 3


@dataclass(frozen=True)
class CopiaBiblioteca:
    conteudo: bytes
    arquivos: int
    fichas: int


@dataclass(frozen=True)
class EstadoBackup:
    dia: str = ""
    arquivos: int = 0


def criar_copia(pasta: Path = PASTA_BIBLIOTECA) -> CopiaBiblioteca:
    """Compacta os textos da biblioteca, sem imagens."""
    caminhos = [
        caminho
        for caminho in sorted(pasta.rglob("*"))
        if caminho.is_file()
        and (caminho.suffix.lower() in EXTENSOES_DADOS or caminho.name == ".gitkeep")
    ]
    memoria = io.BytesIO()
    fichas = 0
    with zipfile.ZipFile(memoria, "w", zipfile.ZIP_DEFLATED) as pacote:
        for caminho in caminhos:
            relativo = caminho.relative_to(pasta)
            item = zipfile.ZipInfo(
                f"biblioteca/{relativo.as_posix()}",
                datetime.now(FUSO_BRASILIA).timetuple()[:6],
            )
            item.compress_type = zipfile.ZIP_DEFLATED
            # Sem isto, a Discloud quebra os acentos dos zips feitos no Windows.
            item.create_system = SISTEMA_UNIX
            item.external_attr = 0o644 << 16
            pacote.writestr(item, caminho.read_bytes())
            if (
                relativo.parts[0] == "fichas"
                and "configurações" not in relativo.parts
                and caminho.suffix.lower() == ".md"
            ):
                fichas += 1
    return CopiaBiblioteca(memoria.getvalue(), len(caminhos), fichas)


def carregar_estado(caminho: Path = ARQUIVO_ESTADO) -> EstadoBackup:
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        return EstadoBackup(str(dados["dia"]), int(dados["arquivos"]))
    except (OSError, ValueError, KeyError, TypeError):
        return EstadoBackup()


def salvar_estado(estado: EstadoBackup, caminho: Path = ARQUIVO_ESTADO) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    temporario = caminho.with_suffix(".tmp")
    temporario.write_text(
        json.dumps({"dia": estado.dia, "arquivos": estado.arquivos}) + "\n",
        encoding="utf-8",
    )
    temporario.replace(caminho)


def backup_pendente(estado: EstadoBackup, agora: datetime) -> bool:
    """O primeiro sai logo; os outros, uma vez por dia a partir da hora marcada."""
    if not estado.dia:
        return True
    local = agora.astimezone(FUSO_BRASILIA)
    return local.hour >= HORA_BACKUP and local.date().isoformat() > estado.dia


def diminuiu_muito(anterior: int, atual: int) -> bool:
    return anterior > 0 and atual < anterior * 0.9
