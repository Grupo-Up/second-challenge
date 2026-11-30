
"""Integracao com o Google Calendar.

Cada responsavel autoriza a propria agenda uma vez (fluxo OAuth em
`app/routes/oauth.py`). O token dele mora em `tokens_calendar` no banco;
este arquivo le o token, cria o evento e devolve o id.

Se o responsavel ainda nao conectou, levantamos `TokenAusente`. Quem
chama (em geral `app/tools/agenda.py`) usa isso para pedir ao grupo que
ele abra o link de autorizacao.
"""

from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from app import tokens
from app.tools.banco import ajustar, conectar

FUSO = "America/Sao_Paulo"
TZ = ZoneInfo(FUSO)
DURACAO_PADRAO = timedelta(hours=1)


class TokenAusente(Exception):
    """O responsavel nunca autorizou o Google Calendar."""

    def __init__(self, responsavel: str):
        super().__init__(f"Responsavel sem token: {responsavel}")
        self.responsavel = responsavel


def _credenciais(responsavel: str) -> Credentials:
    """Le o token do responsavel; refresca se expirou; devolve pronto."""
    creds = tokens.carregar(responsavel)

    if creds is None:
        raise TokenAusente(responsavel)

    # Expirado mas tem refresh_token: renova silenciosamente e regrava.
    if not creds.valid and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        tokens.salvar(responsavel, creds)

    return creds


def _servico(responsavel: str):
    return build(
        "calendar",
        "v3",
        credentials=_credenciais(responsavel),
        cache_discovery=False,
    )


def _titulo(tipo: str, pessoa_idosa: str, especialidade: Optional[str]) -> str:
    if especialidade:
        return f"{tipo.capitalize()} de {especialidade} - {pessoa_idosa}"
    return f"{tipo.capitalize()} - {pessoa_idosa}"


def _descricao(responsavel: str) -> str:
    return f"Compromisso registrado pelo assistente. Responsavel: {responsavel}."


def _janela(data: str, horario: str) -> tuple[str, str]:
    """Janela RFC3339 (inicio, fim) de 1h a partir de data+horario.

    Usada para `events.list` com `timeMin`/`timeMax`: datetimes com fuso.
    """
    inicio = datetime.fromisoformat(f"{data}T{horario}:00").replace(tzinfo=TZ)
    fim = inicio + DURACAO_PADRAO

    return inicio.isoformat(), fim.isoformat()


def conflita(responsavel: str, data: str, horario: str) -> bool:
    """Ha evento na agenda do responsavel que se sobreponha a janela
    de 1h a partir de `data` + `horario`?

    Levanta `TokenAusente` se a pessoa ainda nao autorizou - quem chama
    decide o que fazer sem token.
    """
    inicio, fim = _janela(data, horario)

    resposta = (
        _servico(responsavel)
        .events()
        .list(
            calendarId="primary",
            timeMin=inicio,
            timeMax=fim,
            singleEvents=True,
            maxResults=1,
        )
        .execute()
    )

    return bool(resposta.get("items"))


def criar_evento(
    responsavel: str,
    tipo: str,
    pessoa_idosa: str,
    data: str,
    horario: str,
    especialidade: Optional[str] = None,
    local: Optional[str] = None,
) -> str:
    """Cria o evento no calendario do responsavel e devolve o id do Google.

    `responsavel` e obrigatorio: e quem escolhe em qual agenda o evento vai.
    Qualquer falha (token ausente, rede, API) levanta excecao. Quem chama
    decide se segue, loga ou avisa o grupo.
    """
    inicio = datetime.fromisoformat(f"{data}T{horario}:00")
    fim = inicio + DURACAO_PADRAO

    corpo = {
        "summary": _titulo(tipo, pessoa_idosa, especialidade),
        "description": _descricao(responsavel),
        "start": {"dateTime": inicio.isoformat(), "timeZone": FUSO},
        "end": {"dateTime": fim.isoformat(), "timeZone": FUSO},
    }

    if local:
        corpo["location"] = local

    evento = (
        _servico(responsavel)
        .events()
        .insert(calendarId="primary", body=corpo)
        .execute()
    )

    return evento["id"]


def sincronizar_pendentes(responsavel: str) -> dict:
    """Cria no Google Calendar os compromissos ativos dessa pessoa que
    ficaram sem evento (gravados antes dela autorizar).

    Chamado logo depois do OAuth salvar o token. Devolve quantos foram
    sincronizados e quantos foram cancelados por ja existir evento no
    mesmo horario. Qualquer falha num compromisso e logada e seguimos
    para o proximo - sem desistir do lote inteiro.
    """
    chave = tokens.slug(responsavel)

    # Busca todos pendentes. O responsavel do compromisso e texto livre
    # ("Maysa", "maysa", "Maysa Araujo"): comparar via slug no Python e
    # mais robusto que SQL puro.
    with conectar() as conexao:
        pendentes = conexao.execute(
            ajustar(
                "SELECT id, tipo, pessoa_idosa, especialidade, data, "
                "horario, local, responsavel FROM compromissos "
                "WHERE status = 'ativo' AND evento_calendar IS NULL"
            )
        ).fetchall()

    sincronizados = 0
    conflitos = 0

    for linha in pendentes:
        comp_id, tipo, pessoa, esp, data, horario, local, resp = linha

        if tokens.slug(resp or "") != chave:
            continue

        # Conflito com evento ja existente: cancela o compromisso no
        # banco e nao cria no Calendar.
        try:
            if conflita(resp, data, horario):
                with conectar() as conexao:
                    conexao.execute(
                        ajustar(
                            "UPDATE compromissos SET status = 'cancelado', "
                            "atualizado_em = CURRENT_TIMESTAMP WHERE id = ?"
                        ),
                        (comp_id,),
                    )
                print(
                    f"sincronizar: compromisso {comp_id} cancelado - "
                    f"conflito de horario no Calendar",
                    flush=True,
                )
                conflitos += 1
                continue
        except Exception as erro:
            print(
                f"sincronizar: falha ao checar conflito do compromisso "
                f"{comp_id}:",
                type(erro).__name__,
                flush=True,
            )
            continue

        try:
            evento_id = criar_evento(
                responsavel=resp,
                tipo=tipo,
                pessoa_idosa=pessoa,
                data=data,
                horario=horario,
                especialidade=esp,
                local=local,
            )
        except Exception as erro:
            print(
                f"sincronizar: falha no compromisso {comp_id}:",
                type(erro).__name__,
                flush=True,
            )
            continue

        try:
            with conectar() as conexao:
                conexao.execute(
                    ajustar(
                        "UPDATE compromissos SET evento_calendar = ?, "
                        "atualizado_em = CURRENT_TIMESTAMP WHERE id = ?"
                    ),
                    (evento_id, comp_id),
                )
            sincronizados += 1
        except Exception as erro:
            print(
                f"sincronizar: falha ao atualizar evento_calendar do "
                f"compromisso {comp_id}:",
                type(erro).__name__,
                flush=True,
            )

    return {"sincronizados": sincronizados, "conflitos": conflitos}
