"""Corpo e resposta do POST /agente."""

from typing import Optional

from pydantic import BaseModel


class Entrada(BaseModel):
    # Texto depois do !cuidador
    mensagem: str
    # Base para "amanha" e "quinta-feira"
    data_mensagem: Optional[str] = None
    # JID do grupo no WhatsApp: separa o compromisso de cada familia
    grupo: Optional[str] = None
    # Resolve "eu levo ela". Dado pessoal: nao vai para o log
    autor: Optional[str] = None
    # Id do WhatsApp de quem escreveu (LID): identifica o cuidador
    autor_id: Optional[str] = None


class Saida(BaseModel):
    resposta: Optional[str] = None
    compromisso: Optional[dict] = None
    faltantes: list[str] = []
    # Agente que atendeu: secretario, especialista ou esclarecer
    rota: Optional[str] = None
