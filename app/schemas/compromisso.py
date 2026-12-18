"""Modelo do compromisso, formato dos campos e datas.

Campo desconhecido fica None: nada e preenchido por adivinhacao.
"""

import re
from datetime import date, datetime, time
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from app.config.configuracoes import FUSO as NOME_FUSO

FUSO = ZoneInfo(NOME_FUSO)

# Minimo para o compromisso poder ser agendado
OBRIGATORIOS = ("tipo", "pessoa_idosa", "data", "horario")

FORMATO_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FORMATO_HORARIO = re.compile(r"^\d{2}:\d{2}$")

# Tuplas em vez de `locale`: pt_BR nem sempre existe no Windows
MESES = (
    "janeiro", "fevereiro", "marco", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)

DIAS_DA_SEMANA = (
    "segunda-feira", "terca-feira", "quarta-feira", "quinta-feira",
    "sexta-feira", "sabado", "domingo",
)


def hoje():
    """Data corrente no fuso do projeto, base para datas relativas."""
    return datetime.now(FUSO).date()


def data_com_dia(iso):
    """2026-11-17 -> '2026-11-17, terca-feira'. Sem o dia da semana a LLM erra "quinta"."""
    try:
        dia = date.fromisoformat(str(iso))
    except ValueError:
        return str(iso)

    return f"{dia.isoformat()}, {DIAS_DA_SEMANA[dia.weekday()]}"


def data_por_extenso(iso):
    """AAAA-MM-DD -> '11 de novembro de 2026'. Em codigo porque a LLM errava o dia."""
    if not iso:
        return None

    try:
        data = date.fromisoformat(str(iso))
    except ValueError:
        # Formato invalido e barrado antes de gravar; aqui volta como veio
        return str(iso)

    return f"{data.day:02d} de {MESES[data.month - 1]} de {data.year}"


class Compromisso(BaseModel):
    """Compromisso extraido de uma mensagem do grupo."""

    tipo: Optional[str] = Field(
        None, description="consulta, exame, retorno, outro"
    )
    pessoa_idosa: Optional[str] = None
    especialidade: Optional[str] = None
    data: Optional[str] = Field(None, description="AAAA-MM-DD")
    horario: Optional[str] = Field(None, description="HH:MM")
    local: Optional[str] = None
    responsavel: Optional[str] = Field(
        None, description="so quem aceitou explicitamente a tarefa"
    )
    remarcacao: bool = Field(
        False,
        description=(
            "a mensagem diz que um compromisso ja combinado mudou. So "
            "entao um dado novo pode substituir um dado anterior"
        ),
    )
    classificacao: Literal["cuidado", "fora_do_escopo", "conversa"] = Field(
        "conversa",
        description=(
            "cuidado: compromisso de cuidado da pessoa idosa, o unico caso "
            "que o projeto acompanha. fora_do_escopo: e um compromisso, mas "
            "nao de cuidado. conversa: nao ha compromisso nenhum."
        ),
    )


def dia_da_semana(iso):
    """'2026-11-17' -> 'terca-feira'; None se a data for invalida."""
    try:
        return DIAS_DA_SEMANA[date.fromisoformat(str(iso)).weekday()]
    except ValueError:
        return None


def horario_existe(horario) -> bool:
    """HH:MM no formato certo ainda pode nao existir: '25:00', '14:75'."""
    try:
        time.fromisoformat(str(horario))
    except ValueError:
        return False
    return True


def faltantes(compromisso):
    """Campos obrigatorios ainda ausentes."""
    dados = compromisso if isinstance(compromisso, dict) else compromisso.model_dump()

    return [campo for campo in OBRIGATORIOS if not dados.get(campo)]


def problemas_de_formato(compromisso):
    """Erros de formato ou de coerencia nos dados extraidos."""
    dados = compromisso if isinstance(compromisso, dict) else compromisso.model_dump()

    problemas = []

    valor = dados.get("data")
    if valor:
        if not FORMATO_DATA.match(str(valor)):
            problemas.append(f"data fora do formato AAAA-MM-DD: {valor}")
        else:
            try:
                if date.fromisoformat(valor) < hoje():
                    problemas.append(f"data no passado: {valor}")
            except ValueError:
                problemas.append(f"data inexistente no calendario: {valor}")

    valor = dados.get("horario")
    if valor:
        if not FORMATO_HORARIO.match(str(valor)):
            problemas.append(f"horario fora do formato HH:MM: {valor}")
        elif not horario_existe(valor):
            problemas.append(f"horario inexistente: {valor}")

    return problemas
