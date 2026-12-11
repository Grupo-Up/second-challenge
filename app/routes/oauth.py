
"""Endpoints OAuth: o cuidador conecta a propria agenda do Google.

Dois passos:

    GET /autorizar?convite=<convite assinado>
        Redireciona para o consentimento do Google (o link vai pelo WhatsApp).

    GET /oauth2callback?code=...&state=<o mesmo convite>
        O Google redireciona para ca depois que o cuidador autorizou.
        Trocamos o `code` por um token e gravamos em `tokens_calendar`.

O convite carrega o id do cuidador e a validade, assinados com OAUTH_SEGREDO:
nao da para adivinhar, forjar nem trocar o cuidador.

Usa o OAuth client tipo "Web application" do Google Cloud. O arquivo
`credentials_web.json` vai na raiz do projeto.

A `OAUTH_REDIRECT_URI` vem do .env (sem default). Em dev com ngrok,
coloque la a URL HTTPS do tunel + `/oauth2callback` e cadastre-a no
Google Cloud Console.
"""

import html
import os

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from google_auth_oauthlib.flow import Flow

from app.config.configuracoes import CREDENCIAIS_WEB, SCOPES
from app.database import cuidadores, tokens
from app.integrations import calendario

router = APIRouter()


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


LINK_INVALIDO = (
    "Link invalido ou expirado. Um link novo e enviado ao grupo na proxima "
    "vez que um compromisso seu for registrado."
)

JA_CONECTADA = "Agenda ja conectada. Pode fechar esta pagina."


def _cuidador_do_convite(convite: str) -> int:
    cuidador_id = calendario.ler_convite(convite)

    if cuidador_id is None or cuidadores.buscar(cuidador_id) is None:
        raise HTTPException(status_code=400, detail=LINK_INVALIDO)

    # Uso unico: com a agenda conectada, o mesmo link nao vale de novo
    if tokens.carregar(cuidador_id) is not None:
        raise HTTPException(status_code=400, detail=JA_CONECTADA)

    return cuidador_id


@router.get("/autorizar")
def autorizar(convite: str):
    """Redireciona o cuidador direto para a tela de consentimento do Google."""
    _cuidador_do_convite(convite)

    fluxo = _novo_fluxo()

    # offline + consent: o Google devolve refresh_token toda vez; sem ele o
    # token expira em 1h e a pessoa teria que autorizar de novo.
    # state = o proprio convite: o retorno tambem e conferido
    url, _ = fluxo.authorization_url(
        access_type="offline",
        prompt="consent",
        state=convite,
    )

    return RedirectResponse(url)


@router.get("/oauth2callback", response_class=HTMLResponse)
def oauth2callback(code: str = "", state: str = "", error: str = ""):
    """Recebe o retorno do Google e grava o token do cuidador."""
    if error:
        return HTMLResponse(
            f"<h3>Autorizacao negada: {html.escape(error)}</h3>", status_code=400
        )

    if not code:
        raise HTTPException(status_code=400, detail="Faltou o code do Google")

    cuidador_id = _cuidador_do_convite(state)

    fluxo = _novo_fluxo()
    fluxo.fetch_token(code=code)

    tokens.salvar(cuidador_id, fluxo.credentials)

    # Cria no Calendar o que ficou pendente antes da autorizacao; com
    # conflito de horario, cancela no banco em vez de criar
    try:
        resultado = calendario.sincronizar_pendentes(cuidador_id)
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
