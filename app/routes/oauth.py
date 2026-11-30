
"""Endpoints OAuth: o responsavel conecta a propria agenda do Google.

Dois passos:

    GET /autorizar?user=<nome>
        Devolve o link do Google (para o bot mandar no WhatsApp).

    GET /oauth2callback?code=...&state=<nome>
        O Google redireciona para ca depois que o responsavel autorizou.
        Trocamos o `code` por um token e gravamos em `tokens_calendar`.

Usa o OAuth client tipo "Web application" do Google Cloud. O arquivo
`credentials_web.json` vai na raiz do projeto, ao lado de
`credentials.json` (que continua existindo para o `quickstart.py`).

A `OAUTH_REDIRECT_URI` vem do .env (sem default). Em dev com ngrok,
coloque la a URL HTTPS do tunel + `/oauth2callback` e cadastre-a no
Google Cloud Console.
"""

import os
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from google_auth_oauthlib.flow import Flow

from app import tokens
from app.tools import calendario

router = APIRouter()

RAIZ = Path(__file__).resolve().parents[2]
CREDENCIAIS_WEB = RAIZ / "credentials_web.json"

# Igual ao scope usado em `tokens.py` e `calendario.py`.
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]


def _redirect_uri() -> str:
    """Le a URL de retorno do ambiente. Sem default: tem que estar no .env."""
    uri = os.environ.get("OAUTH_REDIRECT_URI", "").strip()

    if not uri:
        raise HTTPException(
            status_code=500,
            detail=(
                "OAUTH_REDIRECT_URI nao definida no .env. "
                "Coloque a URL do ngrok + /oauth2callback e cadastre-a no "
                "Google Cloud Console."
            ),
        )

    return uri


def _novo_fluxo() -> Flow:
    """Monta o Flow com as credenciais do app. Uma chamada, um Flow novo."""
    if not CREDENCIAIS_WEB.exists():
        raise HTTPException(
            status_code=500,
            detail=(
                "credentials_web.json nao encontrado na raiz do projeto. "
                "Baixe o OAuth client Web do Google Cloud."
            ),
        )

    fluxo = Flow.from_client_secrets_file(
        str(CREDENCIAIS_WEB),
        scopes=SCOPES,
        redirect_uri=_redirect_uri(),
    )

    # Desliga PKCE: sem compartilhar estado entre /autorizar e
    # /oauth2callback, o `code_verifier` gerado no primeiro nao chegaria
    # ao segundo (sao Flows diferentes). O OAuth Web client usa o
    # client_secret para se autenticar no token endpoint.
    fluxo.autogenerate_code_verifier = False
    fluxo.code_verifier = None

    return fluxo


@router.get("/autorizar")
def autorizar(user: str):
    """Redireciona o responsavel `user` direto para a tela de consentimento
    do Google. O bot do WhatsApp pode mandar este link ao grupo: quem
    clicar ja cai no Google, sem passar por JSON nenhum.
    """
    if not user.strip():
        raise HTTPException(status_code=400, detail="Faltou ?user=<nome>")

    fluxo = _novo_fluxo()

    # access_type=offline + prompt=consent: garante que o Google devolva
    # refresh_token toda vez. Sem ele, o token expira em 1h e o usuario
    # precisaria autorizar de novo.
    url, _ = fluxo.authorization_url(
        access_type="offline",
        prompt="consent",
        state=user,
    )

    # 302 para o Google. Clicar em /autorizar?user=... abre direto a tela
    # de consentimento, sem mostrar a URL crua.
    return RedirectResponse(url)


@router.get("/oauth2callback", response_class=HTMLResponse)
def oauth2callback(code: str = "", state: str = "", error: str = ""):
    """Recebe o retorno do Google e grava o token do responsavel."""
    if error:
        return HTMLResponse(
            f"<h3>Autorizacao negada: {error}</h3>", status_code=400
        )

    if not code or not state:
        raise HTTPException(status_code=400, detail="Faltou code ou state")

    fluxo = _novo_fluxo()
    fluxo.fetch_token(code=code)

    tokens.salvar(state, fluxo.credentials)

    # Token recem-salvo: cria no Calendar os compromissos que ficaram
    # pendentes antes da autorizacao. Pendentes com conflito no Calendar
    # sao cancelados no banco, nao criados.
    try:
        resultado = calendario.sincronizar_pendentes(state)
    except Exception as erro:
        print(
            "sincronizar_pendentes falhou:", type(erro).__name__, flush=True
        )
        resultado = {"sincronizados": 0, "conflitos": 0}

    sincronizados = resultado.get("sincronizados", 0)
    conflitos = resultado.get("conflitos", 0)

    partes = []
    if sincronizados:
        partes.append(
            f"<p>{sincronizados} compromisso(s) pendente(s) foram criados "
            f"na sua agenda.</p>"
        )
    if conflitos:
        partes.append(
            f"<p>{conflitos} compromisso(s) foram cancelado(s) por ja "
            f"existir evento no mesmo horario na sua agenda.</p>"
        )

    return HTMLResponse(
        "<h3>Pronto, agenda conectada.</h3>"
        + "".join(partes)
        + "<p>Pode fechar esta pagina e voltar para o WhatsApp.</p>"
    )
