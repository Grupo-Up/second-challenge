"""Cliente do Google Calendar: consulta, cria, atualiza e apaga eventos na agenda do cuidador.

O token e do cuidador (`cuidador_id`). Sem token, levanta `TokenAusente`;
quem chama manda o link de autorizacao.
"""

import base64
import hashlib
import hmac
import os
import time
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.config.configuracoes import FUSO
from app.database import compromissos, tokens

TZ = ZoneInfo(FUSO)
DURACAO_PADRAO = timedelta(hours=1)

# Validade do link de autorizacao
VALIDADE_CONVITE = timedelta(days=7)


# ---------------------------------------------------------------------------
# Convite: o link de autorizacao assinado
# ---------------------------------------------------------------------------


def _segredo() -> Optional[bytes]:
    # Lido a cada chamada: os testes trocam a variavel sem reimportar
    segredo = (os.environ.get("OAUTH_SEGREDO") or "").strip()
    return segredo.encode() if segredo else None


def _b64(dados: bytes) -> str:
    return base64.urlsafe_b64encode(dados).decode().rstrip("=")


def _de_b64(texto: str) -> bytes:
    return base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))


def _assinar(carga: bytes, segredo: bytes) -> str:
    return _b64(hmac.new(segredo, carga, hashlib.sha256).digest())


def gerar_convite(cuidador_id, agora: Optional[float] = None) -> Optional[str]:
    """Codigo do link de autorizacao: id do cuidador e validade, assinados.

    Sem a chave OAUTH_SEGREDO nao da para forjar nem trocar o cuidador.
    Devolve None se a chave nao estiver configurada.
    """
    segredo = _segredo()

    if not segredo:
        return None

    expira = int((agora or time.time()) + VALIDADE_CONVITE.total_seconds())
    carga = f"{cuidador_id}.{expira}".encode()

    return f"{_b64(carga)}.{_assinar(carga, segredo)}"


def ler_convite(convite: str, agora: Optional[float] = None) -> Optional[int]:
    """Id do cuidador se o convite for autentico e estiver no prazo; senao None."""
    segredo = _segredo()

    try:
        carga_b64, assinatura = convite.split(".")
        carga = _de_b64(carga_b64)
        cuidador_id, expira = carga.decode().split(".")
    except (ValueError, UnicodeDecodeError, AttributeError):
        return None

    if not segredo or not hmac.compare_digest(assinatura, _assinar(carga, segredo)):
        return None

    if int(expira) < (agora or time.time()):
        return None

    return int(cuidador_id)


class TokenAusente(Exception):
    """O cuidador nao tem token valido do Google Calendar."""

    def __init__(self, cuidador_id):
        super().__init__(f"Cuidador sem token: {cuidador_id}")
        self.cuidador_id = cuidador_id


def _credenciais(cuidador_id) -> Credentials:
    """Le o token do cuidador; renova se expirou."""
    creds = tokens.carregar(cuidador_id)

    if creds is None:
        raise TokenAusente(cuidador_id)

    # Expirado com refresh_token: renova e regrava
    if not creds.valid and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError as erro:
            # Acesso revogado no Google: o token nao serve mais
            tokens.apagar(cuidador_id)
            raise TokenAusente(cuidador_id) from erro

        tokens.salvar(cuidador_id, creds)

    return creds


def _servico(cuidador_id):
    return build(
        "calendar",
        "v3",
        credentials=_credenciais(cuidador_id),
        cache_discovery=False,
    )


def _titulo(tipo: str, pessoa_idosa: str, especialidade: Optional[str]) -> str:
    if especialidade:
        return f"{tipo.capitalize()} de {especialidade} - {pessoa_idosa}"
    return f"{tipo.capitalize()} - {pessoa_idosa}"


def _descricao(responsavel: str) -> str:
    return f"Compromisso registrado pelo assistente. Responsavel: {responsavel}."


def _inicio(data, horario) -> datetime:
    # Postgres devolve date/time; SQLite, texto: str() e os 5 primeiros do horario cobrem os dois
    return datetime.fromisoformat(f"{data}T{str(horario)[:5]}:00")


def _janela(data, horario) -> tuple[str, str]:
    """Janela RFC3339 (inicio, fim) de 1h a partir de data+horario, com fuso."""
    inicio = _inicio(data, horario).replace(tzinfo=TZ)
    return inicio.isoformat(), (inicio + DURACAO_PADRAO).isoformat()


def conflita(cuidador_id, data, horario, ignorar_evento: Optional[str] = None) -> bool:
    """Ha evento na agenda do cuidador na janela de 1h a partir de `data` + `horario`?

    `ignorar_evento`: ao alterar, o proprio evento nao conta como conflito.
    Levanta `TokenAusente` se o cuidador ainda nao autorizou.
    """
    inicio, fim = _janela(data, horario)

    resposta = (
        _servico(cuidador_id)
        .events()
        .list(
            calendarId="primary",
            timeMin=inicio,
            timeMax=fim,
            singleEvents=True,
            maxResults=10,
        )
        .execute()
    )

    return any(item.get("id") != ignorar_evento for item in resposta.get("items", []))


def _corpo(responsavel, tipo, pessoa_idosa, data, horario, especialidade=None, local=None) -> dict:
    inicio = _inicio(data, horario)

    corpo = {
        "summary": _titulo(tipo, pessoa_idosa, especialidade),
        "description": _descricao(responsavel),
        "start": {"dateTime": inicio.isoformat(), "timeZone": FUSO},
        "end": {"dateTime": (inicio + DURACAO_PADRAO).isoformat(), "timeZone": FUSO},
    }

    if local:
        corpo["location"] = local

    return corpo


def criar_evento(
    cuidador_id,
    responsavel: str,
    tipo: str,
    pessoa_idosa: str,
    data,
    horario,
    especialidade: Optional[str] = None,
    local: Optional[str] = None,
) -> str:
    """Cria o evento na agenda do cuidador e devolve o id do Google.

    Qualquer falha (token ausente, rede, API) levanta excecao: quem chama
    decide se segue, loga ou avisa o grupo.
    """
    corpo = _corpo(responsavel, tipo, pessoa_idosa, data, horario, especialidade, local)

    evento = (
        _servico(cuidador_id)
        .events()
        .insert(calendarId="primary", body=corpo)
        .execute()
    )

    return evento["id"]


def atualizar_evento(
    cuidador_id,
    evento_id: str,
    responsavel: str,
    tipo: str,
    pessoa_idosa: str,
    data,
    horario,
    especialidade: Optional[str] = None,
    local: Optional[str] = None,
) -> None:
    """Substitui o evento pelos dados novos. Falha levanta excecao."""
    corpo = _corpo(responsavel, tipo, pessoa_idosa, data, horario, especialidade, local)

    (
        _servico(cuidador_id)
        .events()
        .update(calendarId="primary", eventId=evento_id, body=corpo)
        .execute()
    )


def apagar_evento(cuidador_id, evento_id: str) -> None:
    """Apaga o evento. Ja apagado no Google (404/410) conta como feito."""
    try:
        (
            _servico(cuidador_id)
            .events()
            .delete(calendarId="primary", eventId=evento_id)
            .execute()
        )
    except HttpError as erro:
        if erro.resp.status not in (404, 410):
            raise


def sincronizar_pendentes(cuidador_id) -> dict:
    """Cria no Google os compromissos ativos do cuidador que ficaram sem evento.

    Chamado logo depois de o cuidador autorizar. Compromisso com horario
    ocupado na agenda e cancelado no banco. Falha num compromisso e logada
    e o lote segue.
    """
    sincronizados = 0
    conflitos = 0

    for linha in compromissos.pendentes_no_calendar(cuidador_id):
        comp_id = linha["id"]

        try:
            if conflita(cuidador_id, linha["data"], linha["horario"]):
                compromissos.cancelar(comp_id)
                print(f"sincronizar: compromisso {comp_id} cancelado - conflito de horario", flush=True)
                conflitos += 1
                continue
        except Exception as erro:
            print(f"sincronizar: falha ao checar conflito do compromisso {comp_id}:",
                  type(erro).__name__, flush=True)
            continue

        try:
            evento_id = criar_evento(
                cuidador_id=cuidador_id,
                responsavel=linha["responsavel"],
                tipo=linha["tipo"],
                pessoa_idosa=linha["pessoa_idosa"],
                data=linha["data"],
                horario=linha["horario"],
                especialidade=linha["especialidade"],
                local=linha["local"],
            )
            compromissos.gravar_evento_calendar(comp_id, evento_id)
            sincronizados += 1
        except Exception as erro:
            print(f"sincronizar: falha no compromisso {comp_id}:", type(erro).__name__, flush=True)

    return {"sincronizados": sincronizados, "conflitos": conflitos}
