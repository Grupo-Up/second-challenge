
"""Endpoints que expoem os agentes ao bot do WhatsApp.

O bot envia a mensagem do grupo e recebe de volta a resposta ao grupo e o
compromisso estruturado.
"""

import hmac
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config.configuracoes import API_KEY, DEBUG_AGENTES
from app.graph.grafo import processar
from app.schemas.compromisso import faltantes
from app.schemas.mensagem import Entrada, Saida
from app.tools.agenda import SUCESSO

router = APIRouter()

bearer = HTTPBearer(auto_error=False)


def exigir_chave(
    credencial: Optional[HTTPAuthorizationCredentials] = Depends(bearer),
) -> None:
    """Recusa o pedido sem a API_KEY no Authorization: Bearer."""
    # Sem chave configurada a rota fica fechada, nunca aberta
    if not API_KEY:
        raise HTTPException(status_code=503, detail="API_KEY nao configurada")

    recebida = credencial.credentials if credencial else ""

    if not hmac.compare_digest(recebida.encode(), API_KEY.encode()):
        raise HTTPException(
            status_code=401,
            detail="Chave de acesso ausente ou invalida",
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.get("/saude")
def saude():
    return {"status": "ok"}


@router.post("/agente", response_model=Saida, dependencies=[Depends(exigir_chave)])
def rodar(entrada: Entrada):
    print("\n--- pedido recebido, executando os agentes ---", flush=True)

    resultado = processar(
        entrada.mensagem,
        entrada.data_mensagem,
        entrada.grupo,
        entrada.autor,
        entrada.autor_id,
    )

    compromisso = resultado["compromisso"]
    pendentes = faltantes(compromisso) if compromisso else []

    # O retorno da tool traz dado de saude: sem DEBUG_AGENTES, so se houve
    # gravacao e se deu certo
    gravacao = resultado.get("gravacao")

    if not gravacao:
        agenda = "nao chamada"
    elif gravacao.startswith(SUCESSO):
        agenda = "gravada"
    else:
        agenda = "nada gravado"

    # Sem DEBUG_AGENTES, so metadados: nada do conteudo da conversa
    print(
        "rota:",
        resultado.get("rota") or "-",
        "| campos ausentes:",
        ", ".join(pendentes) if pendentes else "nenhum",
        "| compromisso encerrado:",
        "sim" if resultado.get("encerrado") else "nao",
        "| agenda:",
        agenda,
        flush=True,
    )

    if DEBUG_AGENTES:
        print("\nCOMPROMISSO:", flush=True)
        for campo, valor in (compromisso or {}).items():
            print(f"  {campo}: {valor}", flush=True)

        if gravacao:
            print("\nRETORNO DA AGENDA:", flush=True)
            print(" ", gravacao, flush=True)

        print("\nRESPOSTA AO GRUPO:", flush=True)
        print(resultado["resposta"], flush=True)

    return {
        "resposta": resultado["resposta"],
        "compromisso": compromisso,
        "faltantes": pendentes,
        "rota": resultado.get("rota"),
    }
